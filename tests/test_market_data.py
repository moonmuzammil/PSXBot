from datetime import UTC, date, datetime

from psx_agent.ingestion.importers import import_bars_file, import_corporate_actions_file
from psx_agent.ingestion.sources import enable_source
from psx_agent.market.bars import parse_bars
from psx_agent.market.calendar import Calendar, SessionStatus, default_calendar_dict
from psx_agent.market.corporate_actions import adjusted_bars

from .conftest import write

HDR = "date,symbol,open,high,low,close,volume\n"


def test_parser_rejects_bad_rows():
    text = HDR + (
        "2026-12-01,AAA,10,11,9,10.5,100\n"
        "2026-12-02,AAA,10,9,11,10,100\n"     # high < low
        "2026-12-05,AAA,10,11,9,11.5,100\n"   # official close above high: kept, high stretched
        "2026-12-03,AAA,0,1,0,1,100\n"        # non-positive
        "not-a-date,AAA,1,1,1,1,1\n"
        "2027-12-01,AAA,1,1,1,1,1\n"          # future
        "2026-12-04,AAA,10,11,9,10,100\n"
        "2026-12-04,AAA,10,11,9,10.2,100\n"   # conflicting duplicate -> both dropped
    )
    res = parse_bars(text, today=date(2026, 12, 11))
    codes = sorted(i[1] for i in res.issues)
    assert [b.session_date for b in res.bars] == ["2026-12-01", "2026-12-05"]
    assert res.bars[1].high == 1150 and res.bars[1].close == 1150
    assert codes == ["BAD_DATE", "CLOSE_OUTSIDE_RANGE", "CONFLICTING_DUPLICATE", "FUTURE_DATE", "NON_POSITIVE_PRICE",
                     "OHLC_INCONSISTENT", "WEEKEND_DATE"]


def test_psx_pipe_format():
    text = "01-Dec-2026|ABC|0801|ABC Ltd|10.00|11.00|9.50|10.50|12,000|10.10|\n"
    res = parse_bars(text, today=date(2026, 12, 11))
    assert res.bars[0].close == 1050 and res.bars[0].volume == 12000


def test_reimport_and_revision(app, tmp_path):
    enable_source(app.db, "owner_psx_prices", "personal use")
    p1 = write(tmp_path, "a.csv", HDR + "2026-12-01,ABC,10,11,9,10.5,100\n")
    assert import_bars_file(app, p1).stats["inserted"] == 1
    again = import_bars_file(app, p1)
    assert again.duplicate_file and again.stats["unchanged"] == 1
    p2 = write(tmp_path, "b.csv", HDR + "2026-12-01,ABC,10,11,9,10.6,100\n")
    assert import_bars_file(app, p2).stats["revised"] == 1
    assert app.db.scalar("SELECT COUNT(*) FROM bar_revisions") == 1
    assert app.db.scalar("SELECT close FROM market_bars WHERE symbol='ABC'") == 1060


def test_calendar_sessions():
    cal = Calendar.from_dict(default_calendar_dict() | {"sessions": {
        "mon_thu": [["09:30", "15:30"]], "friday": [["09:15", "12:00"], ["14:30", "16:30"]], "holidays": ["2026-12-25"]}})
    pkt = lambda d, h, m: datetime(d.year, d.month, d.day, h - 5, m, tzinfo=UTC)  # noqa: E731
    fri = date(2026, 12, 11)
    assert cal.status_at(pkt(fri, 10, 0)) is SessionStatus.OPEN
    assert cal.status_at(pkt(fri, 13, 0)) is SessionStatus.CLOSED  # Friday recess
    assert cal.status_at(pkt(fri, 15, 0)) is SessionStatus.OPEN
    assert cal.status_at(pkt(date(2026, 12, 25), 10, 0)) is SessionStatus.CLOSED  # holiday
    assert cal.status_at(pkt(date(2026, 12, 12), 10, 0)) is SessionStatus.CLOSED  # Saturday
    assert cal.status_at(pkt(date(2027, 6, 1), 10, 0)) is SessionStatus.UNKNOWN  # beyond validity


def test_bonus_adjustment_is_point_in_time(app, tmp_path):
    enable_source(app.db, "owner_psx_prices", "personal use")
    enable_source(app.db, "owner_corporate_actions", "personal use")
    import_bars_file(app, write(tmp_path, "p.csv", HDR + "2026-12-01,ABC,110,110,110,110,100\n2026-12-02,ABC,100,100,100,100,110\n"))
    import_corporate_actions_file(app, write(tmp_path, "c.csv", "symbol,ex_date,type,ratio\nABC,2026-12-02,BONUS,0.10\n"))
    adj = adjusted_bars(app.db, "ABC")
    assert round(adj["close"].iloc[0], 4) == 100.0  # 110 / 1.10
    assert int(adj["raw_close_paisa"].iloc[0]) == 11000  # raw kept
    assert round(adj["volume"].iloc[0]) == 110
    pit = adjusted_bars(app.db, "ABC", as_of=date(2026, 12, 1))
    assert pit["close"].iloc[0] == 110.0  # action not yet known


def test_psx_market_summary_zip(app, tmp_path):
    import io
    import zipfile

    from psx_agent.ingestion.importers import import_bars_file
    from psx_agent.ingestion.sources import enable_source

    lines = [
        "11DEC2026|OGDC|0820|Oil & Gas Dev.Co |230.10|233.50|229.00|232.75|1250000|230.00|",
        "11DEC2026|HUBC|0813|Hub Power Co. |150.00|152.00|149.50|151.20|800000|149.90|",
        "11DEC2026|OGDC-DEC|0820|Oil & Gas Dev.Co |231.00|234.00|230.00|233.00|50000|231.00|",
        "11DEC2026|BADX|0801|Bad Row |10.00|10.50|9.80|11.00|1000|10.00|",
        "11DEC2026|P01GHS020927|36|1 Year GHS |100.00|100.10|99.90|100.00|500|100.00|",
        "11DEC2026|FABLSC|36|FABL Sukuk |100.00|100.00|100.00|100.00|10|100.00|",
        "11DEC2026|AGP-CDEC|40|AGP Ltd |80.00|81.00|79.00|80.50|1000|80.00|",
        "11DEC2026|MZNPETF|0837|Meezan Pak ETF |15.00|15.20|14.90|15.10|90000|15.00|",
        "11DEC2026|DCR|0836|Dolmen City REIT |20.00|20.20|19.90|20.10|30000|20.00|",
        "11DEC2026|ASLPS|0808|Aisha Steel (PR) |12.00|12.20|11.90|12.10|500|12.00|",
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("2026-12-11.lis", "\n".join(lines) + "\n")
    p = tmp_path / "2026-12-11.lis.Z"  # PSX's own file name for a ZIP
    p.write_bytes(buf.getvalue())
    enable_source(app.db, "owner_psx_prices", "PSX data portal daily downloads, personal use")
    rep = import_bars_file(app, p)
    db = app.db
    assert db.scalar("SELECT COUNT(*) FROM market_bars WHERE session_date='2026-12-11'") == 6
    kinds = {r[0]: r[1] for r in db.all("SELECT symbol, kind FROM instruments")}
    assert kinds["OGDC"] == "EQUITY" and kinds["MZNPETF"] == "ETF" and kinds["DCR"] == "OTHER" and kinds["ASLPS"] == "OTHER"
    assert "P01GHS020927" not in kinds and "FABLSC" not in kinds and "AGP-CDEC" not in kinds
    assert db.scalar("SELECT sector FROM instruments WHERE symbol='OGDC'") == "0820"
    assert db.scalar("SELECT close FROM market_bars WHERE symbol='OGDC'") == 23275
    assert db.scalar("SELECT COUNT(*) FROM market_bars WHERE symbol LIKE '%-%'") == 0
    assert any("non-equity rows skipped" in w and "sector 36: 2" in w for w in rep.warnings)
    # PSX's official close above the traded high is kept and the high stretched to it, with a warning
    assert db.one("SELECT high, low, close FROM market_bars WHERE symbol='BADX'")[:] == (1100, 980, 1100)
    assert any("CLOSE_OUTSIDE_RANGE" in w for w in rep.warnings) and not rep.errors


def _xlsx(sheet: str, rows: list[list[str]]) -> bytes:
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def col(i):
        return chr(65 + i)

    body = "".join(
        f'<row r="{r + 1}">' + "".join(f'<c r="{col(i)}{r + 1}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' for i, v in enumerate(row) if v != "")
        + "</row>" for r, row in enumerate(rows))
    m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f'<workbook {m} {rel}><sheets><sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {m}><sheetData>{body}</sheetData></worksheet>")
    return buf.getvalue()


def test_stockintel_market_summary_xlsx(app, tmp_path):
    from psx_agent.ingestion.importers import import_bars_file
    from psx_agent.ingestion.sources import enable_source
    from psx_agent.market.instruments import ensure_instrument

    db = app.db
    ensure_instrument(db, "OGDC", kind="EQUITY", sector="0820")
    ensure_instrument(db, "MZNPETF", kind="ETF", sector="0837")
    rows = [
        ["Symbol", "Name", "Open", "High", "Low", "Close", "Volume", "Change", "Change (%)"],
        ["OGDC", "Oil & Gas Development", "230.1", "233.5", "229", "232.75", "1250000", "2.75", "0.0119"],
        ["MZNPETF", "Meezan Pakistan ETF (ETF)", "15", "15.2", "14.9", "15.1", "90000", "0.1", "0.0066"],
        ["AIRLINK-JAN", "Air Link Communication", "-", "-", "-", "120", "500", "-", "-"],
        ["P06GHS180227", "6 Month GHS", "-", "-", "-", "98", "0", "-", "-"],
        ["CJPL", "New Listing Ltd", "10", "10.5", "9.9", "10.2", "3000", "-", "-"],
        [],
        ["Disclaimer: data provided for information only"],
    ]
    p = tmp_path / "MarketSummary_Stocks_2026-12-10.xlsx"
    p.write_bytes(_xlsx("MarketSummary_Stocks_2026-12-10", rows))
    enable_source(db, "stockintel_exports", "StockIntel support: Excel export allowed for personal use")
    rep = import_bars_file(app, p)
    assert rep.source_id == "stockintel_exports"
    got = {r[0]: r[1] for r in db.all("SELECT symbol, close FROM market_bars WHERE session_date='2026-12-10'")}
    assert got == {"OGDC": 23275, "MZNPETF": 1510, "CJPL": 1020}
    kinds = {r[0]: (r[1], r[2]) for r in db.all("SELECT symbol, kind, sector FROM instruments")}
    assert kinds["OGDC"] == ("EQUITY", "0820") and kinds["MZNPETF"][0] == "ETF"
    assert kinds["CJPL"] == ("OTHER", "UNCLASSIFIED")   # unknown: never counted as a stock until PSX names it
    assert any("UNCLASSIFIED_SYMBOLS" in w for w in rep.warnings)
    assert any("futures" in w for w in rep.warnings) and any("NO_PRICE_SKIPPED" in w for w in rep.warnings)
    # a later PSX file classifies the new listing
    ensure_instrument(db, "CJPL", kind="EQUITY", sector="0802")
    assert db.one("SELECT kind, sector FROM instruments WHERE symbol='CJPL'")[:] == ("EQUITY", "0802")


def test_stockintel_xlsx_needs_date_in_name(app, tmp_path):
    import pytest

    from psx_agent.ingestion.importers import import_bars_file
    from psx_agent.ingestion.sources import enable_source

    p = tmp_path / "export.xlsx"
    p.write_bytes(_xlsx("Sheet1", [["Symbol", "Name", "Open", "High", "Low", "Close", "Volume"], ["OGDC", "x", "1", "1", "1", "1", "1"]]))
    enable_source(app.db, "stockintel_exports", "personal use")
    with pytest.raises(ValueError, match="file name"):
        import_bars_file(app, p)


def test_dividends_adjust_indicator_prices_by_default(app):
    from psx_agent.market.corporate_actions import adjusted_bars
    from psx_agent.market.instruments import ensure_instrument

    db = app.db
    ensure_instrument(db, "DIVCO")
    for d, c in (("2026-12-01", 10000), ("2026-12-02", 10000), ("2026-12-03", 9000)):
        db.execute("INSERT INTO market_bars(symbol, session_date, open, high, low, close, volume, ingested_at) VALUES (?,?,?,?,?,?,?,?)",
                   ("DIVCO", d, c, c, c, c, 100, "x"))
    db.execute("INSERT INTO corporate_actions(symbol, action_type, ex_date, amount, recorded_at) VALUES ('DIVCO','DIVIDEND','2026-12-03',1000,'x')")
    adj = adjusted_bars(db, "DIVCO")
    assert list(adj["close"]) == [90.0, 90.0, 90.0]           # a PKR 10 dividend is not read as a 10% fall
    assert list(adj["raw_close_paisa"]) == [10000, 10000, 9000]  # raw prices kept for fills
    assert list(adjusted_bars(db, "DIVCO", include_dividends=False)["close"]) == [100.0, 100.0, 90.0]
