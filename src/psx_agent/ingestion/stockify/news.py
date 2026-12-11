"""Rule-based news tagging (spec §4.3). Everything stays unverified until the owner marks it verified."""

from __future__ import annotations

import re
from dataclasses import dataclass

CATEGORIES = [
    ("POLICY_RATE", r"\b(policy rate|interest rate|sbp|monetary policy|bps cut|rate cut|rate hike)\b"),
    ("EARNINGS", r"\b(eps|earnings|profit after tax|pat|net profit|results|quarter|1q|2q|3q|4q|9m|1h|fy\d{2})\b"),
    ("DIVIDEND", r"\b(dividend|payout|cash div|interim div|final div)\b"),
    ("CORPORATE_ACTION", r"\b(bonus|right issue|rights issue|split|buyback|book closure)\b"),
    ("MACRO", r"\b(inflation|cpi|imf|current account|fx reserves|rupee|pkr|budget|gdp|tax)\b"),
    ("REGULATORY", r"\b(secp|psx notice|regulator|ban|suspend|suspension|circuit breaker|halt)\b"),
    ("MANAGEMENT", r"\b(ceo|board|chairman|resign|appoint)\b"),
    ("COMMODITY", r"\b(oil price|brent|coal|cement price|urea|gas price|circular debt)\b"),
]
RUMOUR = re.compile(r"\b(rumou?r|sources say|sources said|buzz|unconfirmed|likely to|expected to|speculat|whisper|insider)\b", re.I)
POS = re.compile(r"\b(surge|jump|rise|rises|rose|beat|record|up \d|growth|higher|bullish|upgrade|strong|cut(?:s)? (?:the )?policy rate|rate cut|approve[ds]?)\b", re.I)
NEG = re.compile(r"\b(fall|falls|fell|drop|plunge|miss|loss|lower|bearish|downgrade|weak|hike|suspend|default|penalty|decline)\b", re.I)


@dataclass
class NewsTags:
    headline: str
    category: str
    materiality: str
    sentiment: int
    is_rumour: bool


def tag_news(text: str) -> NewsTags:
    t = text.lower()
    headline = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")[:200]
    category = next((c for c, pat in CATEGORIES if re.search(pat, t)), "OTHER")
    pos, neg = len(POS.findall(text)), len(NEG.findall(text))
    score = max(-2, min(2, pos - neg))
    is_rumour = bool(RUMOUR.search(text))
    materiality = "HIGH" if category in ("POLICY_RATE", "EARNINGS", "REGULATORY", "CORPORATE_ACTION") else (
        "MEDIUM" if category in ("DIVIDEND", "MACRO", "COMMODITY") else "LOW")
    if is_rumour and materiality == "HIGH":
        materiality = "MEDIUM"
    return NewsTags(headline, "RUMOUR" if is_rumour and category == "OTHER" else category, materiality, score, is_rumour)
