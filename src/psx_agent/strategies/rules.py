"""Versioned, transparent strategy rules. Each returns a Proposal, or None when the setup isn't present at all."""

from __future__ import annotations

from .base import (
    Proposal,
    StrategySpec,
    SymbolContext,
    common_counter_evidence,
    finite,
    snapshot_of,
    to_tick_down,
)

FEATURE_KEYS = ("sma20", "sma50", "sma100", "sma200", "ema20", "rsi14", "macd_hist", "atr14", "rel_vol20", "high20_prior",
                "high55_prior", "low10_prior", "last_swing_low", "atv20", "range_pos", "sma50_slope10", "sma100_slope20")


def _levels(ctx: SymbolContext, spec: StrategySpec, stop_pkr: float, entry_pkr: float) -> tuple[int, int, int, int] | None:
    band = float(spec.params.get("entry_band", 0.01))
    tick = ctx.tick_paisa
    entry_high = to_tick_down(entry_pkr, tick)
    entry_low = to_tick_down(entry_pkr * (1 - band), tick)
    stop = to_tick_down(stop_pkr, tick)
    if stop <= 0 or stop >= entry_low:
        return None
    risk = entry_high - stop
    target = to_tick_down((entry_high + risk * float(spec.params["reward_risk"])) / 100, tick)
    return entry_low, entry_high, stop, target


def _evidence(ctx: SymbolContext) -> list[tuple[str, str, str]]:
    ev = [("bar", f"{ctx.symbol}:{ctx.last['session_date']}", "latest daily bar"),
          ("regime", ctx.as_of, ctx.regime.label)]
    for n in ctx.recent_news:
        ev.append(("news", n["news_id"], n["headline"][:80]))
    return ev


def swing_pullback(ctx: SymbolContext, spec: StrategySpec) -> Proposal | None:
    p, last = spec.params, ctx.last
    if not finite(last["sma50"], last["ema20"], last["rsi14"], last["atr14"]):
        return Proposal("NO_TRADE", spec, ctx.symbol, "Not enough history for pullback features.",
                        missing_data=["sma50/ema20/rsi14/atr14"], reason_codes=["INSUFFICIENT_HISTORY"])
    long_ma = last["sma200"] if finite(last["sma200"]) else last["sma100"]
    uptrend = last["close"] > last["sma50"] and (not finite(long_ma) or last["sma50"] > long_ma) and last["sma50_slope10"] > 0
    if not uptrend:
        return None  # setup not present; no record needed
    near_ema = last["close"] <= last["ema20"] * (1 + p["max_above_ema20"])
    rsi_ok = p["rsi_low"] <= last["rsi14"] <= p["rsi_high"]
    momentum = last["rsi_max10"] >= p["prior_rsi_min"]
    snap = snapshot_of(ctx, FEATURE_KEYS)
    if not (near_ema and rsi_ok and momentum):
        codes = [c for c, ok in (("NOT_NEAR_EMA20", near_ema), ("RSI_OUT_OF_RANGE", rsi_ok), ("NO_PRIOR_MOMENTUM", momentum)) if not ok]
        if len(codes) == 3:
            return None
        return Proposal("NO_TRADE", spec, ctx.symbol, "Uptrend present but pullback conditions not met.",
                        reason_codes=codes, snapshot=snap, evidence=_evidence(ctx))
    stop_pkr = min(last["close"] - p["atr_stop_mult"] * last["atr14"],
                   last["last_swing_low"] if finite(last["last_swing_low"]) else 1e18)
    lv = _levels(ctx, spec, stop_pkr, float(last["close"]))
    if lv is None:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Could not place a valid stop below entry.",
                        reason_codes=["INVALID_LEVELS"], snapshot=snap)
    el, eh, st, tg = lv
    risk_pct = (eh - st) / eh
    score = int(1000 * (0.5 + 0.5 * min(1.0, last["sma50_slope10"] * 20)) * (1 - min(0.5, risk_pct)))
    thesis = (f"Uptrend (close {last['close']:.2f} > SMA50 {last['sma50']:.2f}, SMA50 rising) with a pullback to EMA20 "
              f"({last['ema20']:.2f}); RSI {last['rsi14']:.0f} after reaching {last['rsi_max10']:.0f} in the last 10 sessions. "
              f"Stop under {st / 100:.2f} ({risk_pct:.1%} below entry).")
    return Proposal("BUY_CANDIDATE", spec, ctx.symbol, thesis, el, eh, st, tg, score, common_counter_evidence(ctx),
                    evidence=_evidence(ctx), snapshot=snap)


def swing_breakout(ctx: SymbolContext, spec: StrategySpec) -> Proposal | None:
    p, last = spec.params, ctx.last
    if not finite(last["high20_prior"], last["atr14"], last["rel_vol20"]):
        return None
    if last["close"] <= last["high20_prior"]:
        return None
    snap = snapshot_of(ctx, FEATURE_KEYS)
    codes = []
    if last["rel_vol20"] < p["min_rel_volume"]:
        codes.append("LOW_VOLUME_BREAKOUT")
    if last["range_pos"] < p["min_range_pos"]:
        codes.append("WEAK_CLOSE")
    if (last["close"] - last["high20_prior"]) > p["max_extension_atr"] * last["atr14"]:
        codes.append("EXTENDED")
    if ctx.regime.label == "BEAR":
        codes.append("BEAR_REGIME")
    if codes:
        return Proposal("NO_TRADE", spec, ctx.symbol, f"20-session breakout above {last['high20_prior']:.2f} not confirmed.",
                        reason_codes=codes, snapshot=snap, evidence=_evidence(ctx))
    stop_pkr = last["high20_prior"] - p["atr_stop_mult"] * last["atr14"]
    lv = _levels(ctx, spec, stop_pkr, float(last["close"]))
    if lv is None:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Could not place a valid stop below entry.", reason_codes=["INVALID_LEVELS"], snapshot=snap)
    el, eh, st, tg = lv
    score = int(1000 * min(1.0, 0.4 + 0.2 * (last["rel_vol20"] - 1)) * (0.6 + 0.4 * last["range_pos"]))
    thesis = (f"Close {last['close']:.2f} broke the prior 20-session high {last['high20_prior']:.2f} on {last['rel_vol20']:.1f}x "
              f"average volume, closing in the top {100 * (1 - last['range_pos']):.0f}% of the day's range. "
              f"Invalidation: back below {st / 100:.2f}.")
    return Proposal("BUY_CANDIDATE", spec, ctx.symbol, thesis, el, eh, st, tg, score, common_counter_evidence(ctx),
                    evidence=_evidence(ctx), snapshot=snap)


def medium_trend_fund(ctx: SymbolContext, spec: StrategySpec) -> Proposal | None:
    p, last = spec.params, ctx.last
    if not finite(last["sma100"], last["sma100_slope20"], last["atr14"]):
        return None
    if not (last["close"] > last["sma100"] and last["sma100_slope20"] > p["min_sma100_slope20"]):
        return None
    snap = snapshot_of(ctx, FEATURE_KEYS)
    fv = ctx.fundamentals
    if fv is None or fv.score is None:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Medium-term uptrend, but fundamentals are not on file.",
                        missing_data=(fv.missing if fv else ["fundamentals"]), reason_codes=["MISSING_FUNDAMENTALS"], snapshot=snap)
    snap["fundamentals"] = {"score": fv.score, **{k: round(v, 4) for k, v in fv.derived.items()}}
    codes = []
    if fv.score < p["min_fund_score"]:
        codes.append("WEAK_FUNDAMENTALS")
    if finite(last["sma50"]) and last["close"] > last["sma50"] * (1 + p["max_above_sma50"]):
        codes.append("EXTENDED_ABOVE_SMA50")
    ev = _evidence(ctx) + [("fundamentals", f"{ctx.symbol}:{m}:{v[0]}", f"{m}={v[1]} published {v[2]}") for m, v in fv.facts.items()]
    if codes:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Trend present; fundamental or entry conditions not met.",
                        reason_codes=codes, snapshot=snap, evidence=ev)
    lv = _levels(ctx, spec, last["close"] - p["atr_stop_mult"] * last["atr14"], float(last["close"]))
    if lv is None:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Could not place a valid stop.", reason_codes=["INVALID_LEVELS"], snapshot=snap)
    el, eh, st, tg = lv
    thesis = (f"Rising SMA100 ({last['sma100']:.2f}) with fundamentals scoring {fv.score}/4 "
              + ", ".join(f"{k} {v:.2f}" for k, v in fv.derived.items()) + ".")
    counter = common_counter_evidence(ctx) + [f"fundamentals note: {n}" for n in fv.notes]
    return Proposal("BUY_CANDIDATE", spec, ctx.symbol, thesis, el, eh, st, tg, 400 + 100 * fv.score, counter,
                    missing_data=fv.missing, evidence=ev, snapshot=snap)


def stockify_eval(ctx: SymbolContext, spec: StrategySpec) -> Proposal | None:
    """Independently evaluate a Stockify call. Uses the call's levels but applies our own checks."""
    s = ctx.signal
    if s is None:
        return None
    p, last = spec.params, ctx.last
    snap = snapshot_of(ctx, FEATURE_KEYS) | {"signal": {k: s[k] for k in ("signal_id", "entry_low", "entry_high", "stop", "targets")}}
    ev = _evidence(ctx) + [("signal", s["signal_id"], f"Stockify call published {s['published_at']}")]
    codes = list(s.get("use_reasons", []))
    raw_close = int(last["raw_close_paisa"])
    if s["entry_high"] and raw_close > s["entry_high"] * (1 + p["max_above_entry"]):
        codes.append("ENTRY_MISSED")
    if s["stop"] and raw_close <= s["stop"]:
        codes.append("BELOW_STOP_ALREADY")
    if not s["targets"]:
        codes.append("MISSING_TARGET")
    if p.get("require_above_sma50") and finite(last["sma50"]) and last["close"] < last["sma50"]:
        codes.append("BELOW_SMA50")
    if finite(last["rsi14"]) and last["rsi14"] > p["max_rsi"]:
        codes.append("OVERBOUGHT")
    if codes:
        return Proposal("NO_TRADE", spec, ctx.symbol, "Stockify call evaluated and not taken.", reason_codes=codes,
                        snapshot=snap, evidence=ev, signal_id=s["signal_id"])
    entry_high = min(s["entry_high"], raw_close)
    entry_low = min(s["entry_low"], entry_high)
    thesis = (f"Stockify call (entry {s['entry_low'] / 100:.2f}-{s['entry_high'] / 100:.2f}, stop {s['stop'] / 100:.2f}, "
              f"first target {s['targets'][0] / 100:.2f}) passes independent checks: price still in range and above SMA50.")
    return Proposal("BUY_CANDIDATE", spec, ctx.symbol, thesis, entry_low, entry_high, s["stop"], s["targets"][0], 500,
                    common_counter_evidence(ctx), evidence=ev, snapshot=snap, signal_id=s["signal_id"])


RULES = {
    "swing-pullback": swing_pullback,
    "swing-breakout": swing_breakout,
    "medium-trend-fund": medium_trend_fund,
    "stockify-eval": stockify_eval,
}
DEFAULT_SPECS = ("swing_pullback", "swing_breakout", "medium_trend_fund", "stockify_eval")
