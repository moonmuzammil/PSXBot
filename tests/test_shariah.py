from datetime import date

from psx_agent.ingestion.importers import import_shariah_file
from psx_agent.ingestion.sources import enable_source
from psx_agent.shariah.eligibility import ShariahStatus, status_on

from .conftest import write


def test_point_in_time_unknown_and_conflict(app, tmp_path):
    enable_source(app.db, "owner_shariah_list", "official KMI list PDF transcribed by me")
    import_shariah_file(app, write(tmp_path, "a.csv", "symbol\nAAA\nBBB\n"), "LIST_A", date(2026, 7, 1))
    import_shariah_file(app, write(tmp_path, "b.csv", "symbol,status,effective_from\nBBB,NON_COMPLIANT,2026-10-01\n"), "LIST_B")
    assert status_on(app.db, "AAA", date(2026, 6, 30))[0] is ShariahStatus.UNKNOWN  # before effective date
    assert status_on(app.db, "AAA", date(2026, 7, 2))[0] is ShariahStatus.COMPLIANT
    assert status_on(app.db, "CCC", date(2026, 7, 2))[0] is ShariahStatus.UNKNOWN  # not listed is not inferred
    assert status_on(app.db, "BBB", date(2026, 9, 1))[0] is ShariahStatus.COMPLIANT
    assert status_on(app.db, "BBB", date(2026, 10, 2))[0] is ShariahStatus.CONFLICT


def test_later_record_in_same_list_supersedes(app, tmp_path):
    enable_source(app.db, "owner_shariah_list", "official list")
    import_shariah_file(app, write(tmp_path, "a.csv", "symbol,status,effective_from\nAAA,COMPLIANT,2026-01-01\n"), "KMI")
    import_shariah_file(app, write(tmp_path, "b.csv", "symbol,status,effective_from\nAAA,NON_COMPLIANT,2026-07-01\n"), "KMI")
    assert status_on(app.db, "AAA", date(2026, 3, 1))[0] is ShariahStatus.COMPLIANT
    assert status_on(app.db, "AAA", date(2026, 8, 1))[0] is ShariahStatus.NON_COMPLIANT


def test_fixtures_are_synthetic(demo_app):
    assert demo_app.db.scalar("SELECT COUNT(*) FROM instruments WHERE is_synthetic=0") == 0
    assert status_on(demo_app.db, "FX_PHARMA", date(2025, 6, 1))[0] is ShariahStatus.UNKNOWN
