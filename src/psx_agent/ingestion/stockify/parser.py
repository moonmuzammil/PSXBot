"""Deterministic Stockify message parser (spec §4.3).

Rules: extract only what the text states; a missing value stays None; every field gets a confidence (0-100).
The text is untrusted: nothing in it is executed or treated as an instruction.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from ...core.money import to_paisa

NUM = r"(\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)"
RANGE = rf"{NUM}\s*(?:-|–|to|~|/)\s*{NUM}"

LONG_WORDS = r"\b(buy|long|accumulate|add|bullish call|buying)\b"
SHORT_WORDS = r"\b(short\s*sell|short|sell\s*short|bearish call)\b"
UPDATE_PATTERNS = [
    ("TARGET_HIT", r"\b(t(?:arget|gt|p)\s*\d?\s*(?:achieved|hit|done|reached|met)|target(?:s)? (?:achieved|hit|done))\b"),
    ("STOPPED", r"\b(sl|stop\s*loss|stoploss)\s*(?:hit|triggered|taken)|stopped out\b"),
    ("CANCELLED", r"\b(cancel(?:led)?|ignore (?:the )?(?:previous|above|last) call|call withdrawn|avoid (?:this|the) call)\b"),
    ("CLOSED", r"\b(book (?:full )?profit|exit (?:now|all|position)|close (?:the )?position|square off)\b"),
    ("REVISED", r"\b(revised|revise|trail(?:ing)?|update[d]?|modify|modified|new)\s+(sl|stop\s*loss|stoploss|target|tp|entry)\b"),
]
INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior) instructions|you are (now )?an? (ai|assistant)|system\s*:|<\s*script|"
    r"execute|run (this|the following)|transfer|password|otp|api[_ -]?key|place (an? )?order)",
    re.I,
)
HORIZON = [
    (r"\bintra\s*-?day\b", 1, "INTRADAY"),
    (r"(?<![\d.])(\d{1,2})(?:\s*(?:-|to)\s*(\d{1,2}))?\s*(?:trading\s*)?(?:days|sessions)\b", None, "DAYS"),
    (r"(?<![\d.])(\d{1,2})(?:\s*(?:-|to)\s*(\d{1,2}))?\s*weeks?\b", None, "WEEKS"),
    (r"(?<![\d.])(\d{1,2})(?:\s*(?:-|to)\s*(\d{1,2}))?\s*months?\b", None, "MONTHS"),
    (r"\bshort\s*term\b", 10, "SHORT_TERM"),
    (r"\bswing\b", 15, "SWING"),
    (r"\b(medium|mid)\s*term\b", 60, "MEDIUM"),
    (r"\blong\s*term\b", 120, "LONG_TERM"),
]


@dataclass
class ParsedCall:
    kind: str                       # CALL | CALL_UPDATE | NEWS | OTHER
    symbols: list[str] = field(default_factory=list)
    symbol: str | None = None
    side: str | None = None         # LONG | SHORT
    entry_low: int | None = None    # paisa
    entry_high: int | None = None
    targets: list[int] = field(default_factory=list)
    stop: int | None = None
    horizon_sessions: int | None = None
    horizon_label: str | None = None
    update_kind: str | None = None
    confidence: dict[str, int] = field(default_factory=dict)
    overall_confidence: int = 0
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def clean_text(text: str) -> str:
    text = text.replace("‎", "").replace("‏", "").replace("\r", "")
    return "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)


def _p(v: str) -> int | None:
    try:
        return to_paisa(v)
    except (ValueError, InvalidOperation):
        return None


def find_symbols(text: str, known: set[str]) -> tuple[list[str], list[str]]:
    """Return (known symbols mentioned, unknown ticker-like tokens tagged with # or $)."""
    tokens = re.findall(r"[#$]?\b[A-Z][A-Z0-9_]{1,11}\b", text.upper())
    found, unknown = [], []
    for t in tokens:
        bare = t.lstrip("#$")
        if bare in known:
            if bare not in found:
                found.append(bare)
        elif t[0] in "#$" and bare not in unknown:
            unknown.append(bare)
    return found, unknown


_STOP_WORDS = {"BUY", "SELL", "SL", "TP", "TGT", "LONG", "SHORT", "PSX", "KSE", "KMI", "CMP", "LTP", "PKR", "RS", "BR", "T1", "T2", "T3"}


def parse_message(text: str, known_symbols: set[str]) -> ParsedCall:
    raw = clean_text(text)
    t = raw.lower()
    # "target 1 125" / "T2: 130" -> drop the target index so it is not read as a price
    t = re.sub(r"\b(t|tp|tgt|target)\s?[1-5]\b(?=\s*[:=\-]?\s*\d)", "tp", t)
    flags: list[str] = []
    if INJECTION.search(raw):
        flags.append("SUSPICIOUS_INSTRUCTIONS")
    syms, unknown = find_symbols(raw, known_symbols)
    if not syms:
        # bare uppercase token right after buy/sell, e.g. "Buy XYZ" for a symbol not in our instrument list
        m = re.search(r"\b(?i:buy|sell|short|long|accumulate)\s+([A-Z][A-Z0-9_]{1,11})\b", raw)
        if m and m.group(1) not in _STOP_WORDS:
            unknown.append(m.group(1))
    pc = ParsedCall(kind="OTHER", symbols=syms)

    for kind, pat in UPDATE_PATTERNS:
        if re.search(pat, t):
            pc.update_kind = kind
            break

    is_short = bool(re.search(SHORT_WORDS, t))
    is_long = bool(re.search(LONG_WORDS, t)) and not is_short
    has_levels = bool(re.search(r"\b(sl|stop\s*loss|stoploss|tp|tgt|target|entry|buy\s*(?:at|range|between|@)|br)\b", t))

    if not (is_long or is_short) and re.search(r"\b(entry|br)\b", t) and re.search(r"\b(sl|stop\s*loss|stoploss)\b", t):
        is_long = True  # entry + stop with no direction word: read as a long call, at lower confidence
        flags.append("SIDE_INFERRED")
    if pc.update_kind and (syms or unknown):
        pc.kind = "CALL_UPDATE"
    elif (is_long or is_short) and (syms or unknown) and has_levels:
        pc.kind = "CALL"
    elif syms or len(raw) > 40:
        pc.kind = "NEWS"
    else:
        pc.kind = "OTHER"

    conf = pc.confidence
    # symbol
    cand = syms or unknown
    if len(cand) == 1:
        pc.symbol = cand[0]
        conf["symbol"] = 100 if syms else 40
        if not syms:
            flags.append("UNKNOWN_SYMBOL")
    elif len(cand) > 1:
        # choose the one directly after the action word if present
        m = re.search(r"\b(?:buy|sell|short|long|accumulate)\s+[#$]?([A-Za-z][A-Za-z0-9_]{1,11})\b", raw)
        if m and m.group(1).upper() in cand:
            pc.symbol = m.group(1).upper()
            conf["symbol"] = 70
        else:
            conf["symbol"] = 0
        flags.append("MULTIPLE_SYMBOLS")
    else:
        conf["symbol"] = 0

    # side
    if is_short:
        pc.side, conf["side"] = "SHORT", 100
    elif is_long:
        pc.side, conf["side"] = "LONG", 70 if "SIDE_INFERRED" in flags else 100
    else:
        conf["side"] = 0

    # entry
    SYM = r"(?:[#$]?[a-z][a-z0-9_]{1,11}\s+)?"
    VERB = rf"(?:entry|br|(?:buy(?:ing)?|accumulate|short\s*sell|sell|short)\s+{SYM}(?:range|between|zone|at|@)?)"
    m = re.search(rf"\b{VERB}\s*[:@=]?\s*(?:rs\.?|pkr)?\s*{RANGE}", t)
    if m:
        a, b = _p(m.group(1)), _p(m.group(2))
        if a and b:
            pc.entry_low, pc.entry_high = min(a, b), max(a, b)
            conf["entry"] = 100
    if pc.entry_low is None:
        m = re.search(rf"\b(?:{VERB}|cmp)\s*[:@=]?\s*(?:rs\.?|pkr)?\s*{NUM}", t) or re.search(rf"@\s*{NUM}", t)
        if m:
            v = _p(m.group(1))
            if v:
                pc.entry_low = pc.entry_high = v
                conf["entry"] = 80 if "cmp" not in m.group(0) else 60
    conf.setdefault("entry", 0)

    # targets
    targets: list[int] = []
    for m in re.finditer(rf"\b(?:t\d|tp\d?|tgt\d?|targets?\d?)\s*[:=\-]?\s*((?:{NUM}\s*(?:/|,|&|and|-)?\s*)+)", t):
        for v in re.findall(NUM, m.group(1)):
            p = _p(v)
            if p and p not in targets:
                targets.append(p)
    if pc.kind == "CALL_UPDATE" and pc.update_kind != "REVISED":
        targets = []  # "target achieved" messages carry no new target levels
    pc.targets = sorted(targets)
    conf["targets"] = 100 if targets else 0

    # stop
    m = (re.search(rf"\b(?:sl|stop\s*loss|stoploss|stop)\s*[:=\-@]?\s*(?:rs\.?|pkr)?\s*(?:below|under|<)?\s*{NUM}", t)
         or re.search(rf"\bclos(?:e|ing)\s*(?:below|under)\s*{NUM}", t)
         or re.search(rf"\b(?:sl|stop\s*loss|stoploss)\b[^\d\n]{{0,25}}\bto\s*{NUM}", t))
    if m:
        pc.stop = _p(m.group(1))
        conf["stop"] = 100 if pc.stop else 0
    conf.setdefault("stop", 0)

    # horizon
    for pat, sessions, label in HORIZON:
        hm = re.search(pat, t)
        if not hm:
            continue
        if sessions is None:
            nums = [int(x) for x in hm.groups() if x]
            n = max(nums) if nums else 0
            sessions = n if label == "DAYS" else n * 5 if label == "WEEKS" else n * 21
        pc.horizon_sessions, pc.horizon_label = sessions, label
        conf["horizon"] = 80
        break
    conf.setdefault("horizon", 0)
    if pc.horizon_label == "INTRADAY":
        flags.append("INTRADAY_NOT_ALLOWED")

    # consistency checks (never "fix" numbers, only flag them)
    if pc.side == "LONG" and pc.entry_low:
        if pc.stop and pc.stop >= pc.entry_low:
            flags.append("STOP_NOT_BELOW_ENTRY")
            conf["stop"] = min(conf["stop"], 30)
        if pc.targets and min(pc.targets) <= (pc.entry_high or pc.entry_low):
            flags.append("TARGET_NOT_ABOVE_ENTRY")
            conf["targets"] = min(conf["targets"], 30)
    if pc.entry_low and pc.entry_high and pc.entry_high > pc.entry_low * 1.15:
        flags.append("WIDE_ENTRY_RANGE")
        conf["entry"] = min(conf["entry"], 50)

    if pc.kind == "CALL":
        required = [conf["symbol"], conf["side"], conf["entry"], conf["stop"]]
        pc.overall_confidence = min(required)
        missing = [k for k in ("symbol", "side", "entry", "stop") if conf[k] == 0]
        if missing:
            flags.append("MISSING_" + "_".join(m.upper() for m in missing))
    elif pc.kind == "CALL_UPDATE":
        pc.overall_confidence = conf["symbol"]
    pc.flags = flags
    return pc


def safe_decimal(v: str) -> Decimal | None:
    try:
        return Decimal(v)
    except InvalidOperation:
        return None
