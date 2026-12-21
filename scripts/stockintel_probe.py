"""Read-only StockIntel history PROBE (test fetch for a few symbols). Standalone script.

StockIntel support (21 Dec 2026, relayed by the owner) suggested testing the 1d history call. Usage:
    python stockintel_probe.py --token local_data_real/stockintel.token OGDC HUBC

Original notes:
Read-only StockIntel history downloader (daily candles over the StockIntel Trading API).

Safety design:
- This module can only build two kinds of request: SubmitOtp (tag 16) and GetHistorical (tag 46). The frame
  encoder refuses any other command tag, and there is no code here for orders, cancels, accounts or quotes.
- The API token is read from a local file and only ever sent in the WebSocket Authorization header. It is never
  printed, logged, stored in the database or written to any output file.
- The emailed one-time code is asked for through a callback (getpass in the CLI). It is never stored.
- Nothing runs unless the `stockintel_api` source has been enabled with an entitlement note (the owner records what
  StockIntel said about storing the data), so the data-use decision is the owner's, on record.

Protocol (github.com/capitalstake/stockintel-trading, api-reference.md and capri.proto, read 2026-12-18):
binary protobuf frames on wss://trading.stockintel.com/ws/v1 with subprotocol capri.v1. The tiny protobuf codec
below covers only the fields used here, so no generated code or protobuf runtime is needed.
"""

from __future__ import annotations

import csv
import io
import os
import stat
import struct
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PKT = ZoneInfo("Asia/Karachi")

URL = "wss://trading.stockintel.com/ws/v1"
SUBPROTOCOL = "capri.v1"
MARKET_REG = 1
MAX_DAILY_RANGE_DAYS = 90          # GetHistorical caps a 1d request at 90 days of range
TAG_SUBMIT_OTP = 16
TAG_GET_HISTORICAL = 46
ALLOWED_COMMAND_TAGS = frozenset({TAG_SUBMIT_OTP, TAG_GET_HISTORICAL})   # read-only: nothing that trades

ERROR_CODES = {1: "INVALID_REQUEST", 2: "UNAUTHENTICATED", 3: "PERMISSION_DENIED", 6: "RATE_LIMITED",
               7: "UPSTREAM_UNAVAILABLE", 9: "INTERNAL", 12: "OTP_REQUIRED", 13: "INVALID_OTP", 14: "QUOTA_EXCEEDED"}
FORBIDDEN_403 = {
    "not_eligible": "StockIntel says this account wasn't opened through StockIntel, so the API isn't available to it.",
    "invalid_plan": "StockIntel says your subscription isn't active. Renew it, then try again.",
    "ip_not_allowed": "StockIntel says this computer's IP address isn't on the token's allow-list.",
}


class StockIntelError(RuntimeError):
    pass


class ApiError(StockIntelError):
    def __init__(self, code: int, message: str, reason: str, retry_after_ms: int = 0):
        self.code, self.reason, self.retry_after_ms = code, reason, retry_after_ms
        super().__init__(f"{ERROR_CODES.get(code, code)}: {message} ({reason})")


# ------------------------------------------------------------------ minimal protobuf wire codec
def _varint(n: int) -> bytes:
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _key(field_no: int, wire: int) -> bytes:
    return _varint((field_no << 3) | wire)


def _len_field(field_no: int, payload: bytes) -> bytes:
    return _key(field_no, 2) + _varint(len(payload)) + payload


def _str_field(field_no: int, s: str) -> bytes:
    return _len_field(field_no, s.encode()) if s else b""


def _int_field(field_no: int, n: int) -> bytes:
    return _key(field_no, 0) + _varint(n) if n else b""


def _timestamp(dt: datetime) -> bytes:
    secs = int(dt.timestamp())
    return _int_field(1, secs)


def encode_client_frame(request_id: str, command_tag: int, command: bytes) -> bytes:
    """ClientFrame{request_id=1, oneof command}. Only the read-only commands may be encoded."""
    if command_tag not in ALLOWED_COMMAND_TAGS:
        raise PermissionError(f"command tag {command_tag} is not allowed: this client is read-only")
    if not request_id:
        raise ValueError("request_id is required")
    return _str_field(1, request_id) + _len_field(command_tag, command)


def submit_otp_request(code: str) -> bytes:
    return _str_field(1, code)


def get_historical_request(symbol: str, interval: str, time_from: datetime, time_to: datetime,
                           market: int = MARKET_REG) -> bytes:
    return (_int_field(1, market) + _str_field(2, symbol) + _str_field(3, interval)
            + _len_field(4, _timestamp(time_from)) + _len_field(5, _timestamp(time_to)))


def _fields(buf: bytes) -> Iterable[tuple[int, int, object]]:
    """Yield (field_no, wire_type, value). Value is int for varint, bytes for len-delimited, bytes for fixed."""
    i, n = 0, len(buf)

    def varint() -> int:
        nonlocal i
        shift = result = 0
        while True:
            if i >= n:
                raise StockIntelError("truncated frame")
            b = buf[i]
            i += 1
            result |= (b & 0x7F) << shift
            if not b & 0x80:
                return result
            shift += 7

    while i < n:
        k = varint()
        fno, wire = k >> 3, k & 7
        if wire == 0:
            yield fno, wire, varint()
        elif wire == 1:
            yield fno, wire, buf[i:i + 8]
            i += 8
        elif wire == 2:
            ln = varint()
            yield fno, wire, buf[i:i + ln]
            i += ln
        elif wire == 5:
            yield fno, wire, buf[i:i + 4]
            i += 4
        else:
            raise StockIntelError(f"unsupported wire type {wire}")


def _signed32(v: int) -> int:
    v &= (1 << 64) - 1
    return v - (1 << 64) if v >= 1 << 63 else v


def _decode_timestamp(b: bytes) -> datetime:
    secs = nanos = 0
    for f, _, v in _fields(b):
        if f == 1:
            secs = _signed32(v)
        elif f == 2:
            nanos = v
    return datetime.fromtimestamp(secs + nanos / 1e9, tz=UTC)


def _decode_quotas(b: bytes) -> dict:
    q: dict = {"historical_data": {}}
    for f, _, v in _fields(b):
        if f == 2:
            q["api_requests_per_minute"] = _signed32(v)
        elif f == 7:
            q["historical_data_days"] = _signed32(v)
        elif f == 13:
            interval, days = "", 0
            for f2, _, v2 in _fields(v):
                if f2 == 1:
                    interval = v2.decode()
                elif f2 == 2:
                    days = _signed32(v2)
            q["historical_data"][interval.lower()] = days
    return q


def _decode_welcome(b: bytes) -> dict:
    w = {"otp_required": False, "has_email": False, "otp_message": "", "environment": "", "quotas": None}
    for f, _, v in _fields(b):
        if f == 1:
            w["environment"] = v.decode()
        elif f == 5:
            w["otp_required"] = bool(v)
        elif f == 6:
            w["has_email"] = bool(v)
        elif f == 7:
            w["otp_message"] = v.decode()
        elif f == 8:
            w["quotas"] = _decode_quotas(v)
    return w


def _decode_error(b: bytes) -> ApiError:
    code, message, reason, retry = 0, "", "", 0
    for f, _, v in _fields(b):
        if f == 1:
            code = v
        elif f == 2:
            message = v.decode()
        elif f == 3:
            reason = v.decode()
        elif f == 4:
            for f2, _, v2 in _fields(v):
                if f2 == 1:
                    retry = v2
    return ApiError(code, message, reason, retry)


@dataclass
class Candle:
    session_date: str
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass
class HistoryResult:
    symbol: str
    candles: list[Candle] = field(default_factory=list)
    served_from: datetime | None = None
    served_to: datetime | None = None


def _decode_history(b: bytes) -> HistoryResult:
    res = HistoryResult("")
    for f, _, v in _fields(b):
        if f == 2:
            res.symbol = v.decode()
        elif f == 4:
            ts, vals, vol = None, {}, 0
            for f2, w2, v2 in _fields(v):
                if f2 == 1:
                    ts = _decode_timestamp(v2)
                elif f2 in (2, 3, 4, 5) and w2 == 1:
                    vals[f2] = struct.unpack("<d", v2)[0]
                elif f2 == 6:
                    vol = _signed32(v2)
            if ts is not None:
                res.candles.append(Candle(ts.astimezone(PKT).date().isoformat(), vals.get(2, 0.0), vals.get(3, 0.0),
                                          vals.get(4, 0.0), vals.get(5, 0.0), vol))
        elif f == 5:
            res.served_from = _decode_timestamp(v)
        elif f == 6:
            res.served_to = _decode_timestamp(v)
    return res


def decode_server_frame(buf: bytes) -> tuple[str, str, object]:
    """Return (request_id, kind, payload). Kinds this client acts on: welcome, submit_otp, get_historical, error."""
    rid, kind, payload = "", "other", None
    for f, _, v in _fields(buf):
        if f == 1:
            rid = v.decode()
        elif f == 2:
            kind, payload = "welcome", _decode_welcome(v)
        elif f == 16:
            kind = "submit_otp"
            payload = {"quotas": None}
            for f2, _, v2 in _fields(v):
                if f2 == 3:
                    payload["quotas"] = _decode_quotas(v2)
        elif f == 30:
            kind, payload = "error", _decode_error(v)
        elif f == 46:
            kind, payload = "get_historical", _decode_history(v)
    return rid, kind, payload


# ------------------------------------------------------------------ token file
def check_token_file(path: Path) -> dict[str, bool]:
    """Checks the token file without returning or printing its contents."""
    out = {"exists": path.is_file(), "live_prefix": False, "single_line": False, "private": False}
    if not out["exists"]:
        return out
    raw = path.read_bytes()
    text = raw.decode("utf-8", "replace").strip()
    out["live_prefix"] = text.startswith("si_lv_")
    out["single_line"] = bool(text) and not any(c.isspace() for c in text) and not raw.startswith(b"{\\rtf")
    out["private"] = not (path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
    return out


def read_token(path: Path) -> str:
    chk = check_token_file(path)
    if not chk["exists"]:
        raise StockIntelError(f"token file not found: {path}")
    if not chk["single_line"]:
        raise StockIntelError("token file must hold just the token on one line, as plain text (not rich text)")
    if not chk["private"]:
        os.chmod(path, 0o600)
    return path.read_text().strip()


# ------------------------------------------------------------------ session
class Transport:
    """What the client needs from a WebSocket: send bytes, receive bytes, close."""

    def send(self, data: bytes) -> None: ...
    def recv(self, timeout: float) -> bytes: ...
    def close(self) -> None: ...


class WebSocketTransport(Transport):
    def __init__(self, token: str, url: str = URL, open_timeout: float = 20.0):
        try:
            from websockets.sync.client import connect
        except ImportError as e:  # pragma: no cover - depends on install
            raise StockIntelError("the 'websockets' package is needed: pip install 'websockets>=14'") from e
        try:
            self._ws = connect(url, subprotocols=[SUBPROTOCOL], additional_headers={"Authorization": f"Bearer {token}"},
                               compression=None, open_timeout=open_timeout, max_size=2**24)
        except Exception as e:  # noqa: BLE001 - map HTTP refusals to plain messages, never echo the token
            resp = getattr(e, "response", None)
            if resp is None:
                raise StockIntelError(f"could not connect to StockIntel: {type(e).__name__}") from None
            status = resp.status_code
            body = (resp.body or b"").decode("utf-8", "replace").strip()
            if status == 401:
                raise StockIntelError("StockIntel refused the token (401). It may be wrong or expired; make a new one.") from None
            if status == 403:
                raise StockIntelError(FORBIDDEN_403.get(body, f"StockIntel refused access (403: {body})")) from None
            raise StockIntelError(f"StockIntel connection failed (HTTP {status})") from None

    def send(self, data: bytes) -> None:
        self._ws.send(data)

    def recv(self, timeout: float) -> bytes:
        msg = self._ws.recv(timeout=timeout)
        if isinstance(msg, str):
            raise StockIntelError("unexpected text frame")
        return msg

    def close(self) -> None:
        self._ws.close()


class HistoryClient:
    def __init__(self, transport: Transport, ask_code: Callable[[str], str], sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print, recv_timeout: float = 30.0):
        self.t, self.ask_code, self.sleep, self.log, self.recv_timeout = transport, ask_code, sleep, log, recv_timeout
        self.quotas: dict | None = None
        self.environment = ""
        self._last_request = 0.0

    def _await(self, rid: str) -> tuple[str, object]:
        deadline = time.monotonic() + self.recv_timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise StockIntelError("timed out waiting for StockIntel")
            got_rid, kind, payload = decode_server_frame(self.t.recv(timeout=left))
            if got_rid == rid:
                return kind, payload
            if kind == "error" and not got_rid:
                raise payload  # envelope-level error
            # pushes (session status, executions for other apps, etc.) are ignored

    def _call(self, tag: int, body: bytes) -> tuple[str, object]:
        rid = str(uuid.uuid4())
        self.t.send(encode_client_frame(rid, tag, body))
        return self._await(rid)

    def start(self) -> dict:
        _, kind, w = decode_server_frame(self.t.recv(timeout=self.recv_timeout))
        if kind != "welcome":
            raise StockIntelError(f"expected Welcome, got {kind}")
        self.environment = w["environment"]
        if w["otp_required"]:
            if not w["has_email"]:
                raise StockIntelError("StockIntel needs a code but has no email on file. Add an email in StockIntel settings.")
            for attempt in range(3):
                code = self.ask_code(w["otp_message"] or "Enter the 5-digit code StockIntel emailed you").strip()
                kind, p = self._call(TAG_SUBMIT_OTP, submit_otp_request(code))
                if kind == "submit_otp":
                    self.quotas = p["quotas"]
                    break
                if kind == "error" and p.code == 13 and attempt < 2:
                    self.log("That code wasn't accepted. Check the newest email and try again.")
                    continue
                raise p if isinstance(p, ApiError) else StockIntelError(f"unexpected reply {kind}")
        else:
            self.quotas = w["quotas"]
        return self.quotas or {}

    def daily_depth(self) -> int | None:
        """Trading days of daily history the plan grants (-1 = unlimited, 0/None = none)."""
        if not self.quotas:
            return None
        return self.quotas["historical_data"].get("1d", self.quotas.get("historical_data_days"))

    def _pace(self) -> None:
        rpm = (self.quotas or {}).get("api_requests_per_minute", 30)
        gap = 2.0 if rpm in (None, -1) else (60.0 / max(rpm, 1)) * 1.1
        wait = self._last_request + gap - time.monotonic()
        if wait > 0:
            self.sleep(wait)
        self._last_request = time.monotonic()

    def history(self, symbol: str, start: date, end: date) -> HistoryResult:
        """Daily candles for one symbol, paging in windows the API accepts."""
        out = HistoryResult(symbol)
        cur = start
        while cur <= end:
            win_end = min(end, cur + timedelta(days=MAX_DAILY_RANGE_DAYS - 1))
            t_from = datetime.combine(cur, datetime.min.time(), PKT)
            t_to = datetime.combine(win_end, datetime.max.time().replace(microsecond=0), PKT)
            for attempt in range(5):
                self._pace()
                kind, p = self._call(TAG_GET_HISTORICAL, get_historical_request(symbol, "1d", t_from, t_to))
                if kind == "get_historical":
                    out.candles.extend(p.candles)
                    out.served_from = out.served_from or p.served_from
                    out.served_to = p.served_to
                    break
                if kind == "error" and p.code in (6, 7) and attempt < 4:
                    self.sleep(max(p.retry_after_ms / 1000.0, 2.0 * (attempt + 1)))
                    continue
                if kind == "error" and p.reason == "historical_window_not_entitled":
                    break  # the whole window is older than the plan reaches
                raise p if isinstance(p, ApiError) else StockIntelError(f"unexpected reply {kind}")
            cur = win_end + timedelta(days=1)
        return out

    def close(self) -> None:
        self.t.close()


def candles_csv(results: Iterable[HistoryResult]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "symbol", "open", "high", "low", "close", "volume"])
    for r in results:
        seen = set()
        for c in r.candles:
            if c.session_date in seen:
                continue
            seen.add(c.session_date)
            w.writerow([c.session_date, r.symbol, f"{c.open:.2f}", f"{c.high:.2f}", f"{c.low:.2f}", f"{c.close:.2f}", c.volume])
    return buf.getvalue()


def main(argv=None) -> int:
    import argparse
    import getpass

    ap = argparse.ArgumentParser(description="Read-only StockIntel daily-history test fetch")
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--token", required=True, type=Path)
    ap.add_argument("--days", type=int, default=90, help="calendar days back from today (max 90 = one request)")
    ap.add_argument("--csv", type=Path, help="optional: write candles here (date,symbol,open,high,low,close,volume)")
    a = ap.parse_args(argv)
    token = read_token(a.token)
    client = HistoryClient(WebSocketTransport(token), ask_code=lambda msg: getpass.getpass(f"{msg}\nCode (hidden): "))
    try:
        q = client.start()
        print(f"Connected ({client.environment}). Plan: daily history depth = {client.daily_depth()} trading days "
              f"(-1 = unlimited); requests/minute = {q.get('api_requests_per_minute')}; intervals = {sorted(q.get('historical_data', {}))}")
        end = datetime.now(PKT).date()
        start = end - timedelta(days=min(a.days, MAX_DAILY_RANGE_DAYS) - 1)
        results = []
        for sym in a.symbols:
            r = client.history(sym.upper(), start, end)
            results.append(r)
            c = r.candles
            served = r.served_from.astimezone(PKT).date() if r.served_from else None
            print(f"{r.symbol}: {len(c)} daily candles; asked from {start}, served from {served}")
            for x in (c[:2] + c[-3:]) if len(c) > 5 else c:
                print(f"   {x.session_date}  O {x.open:.2f}  H {x.high:.2f}  L {x.low:.2f}  C {x.close:.2f}  V {x.volume}")
        if a.csv:
            a.csv.write_text(candles_csv(results))
            print(f"Wrote {a.csv}")
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
