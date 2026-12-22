"""Auto-Strategie: alle Kombinationen von Quotenbändern auswerten.

Nimmt dieselben Filter wie die Strategie-Seite, entfernt die Quotengrenzen der gewählten
Dimensionen (z. B. Home-Quote, Over-Quote), wertet einmal alle Wetten der gewählten Märkte
aus und teilt sie dann in Bänder (Home 1.01–1.3 × Over 1.51–1.7 …). Für jede Zelle:
Profit, ROI, Trefferquote, Ø Quote, xROI, Max-Drawdown und ROI je Zeithälfte.

Die Einzelwetten bleiben kurz im Speicher (Token), damit beliebige Zellen danach zu
Gruppen zusammengefasst werden können, ohne neu zu rechnen.
"""
from __future__ import annotations

import bisect
import secrets
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services import strategy_service as strat
from services import web_strategy_service as web_strat

# Dimension → (Quotenfeld im Ergebnis, Filter-Schlüssel min/max)
DIMS: Dict[str, Tuple[str, str, str]] = {
    "home": ("home_quote", "odds_home_min", "odds_home_max"),
    "draw": ("draw_quote", "odds_draw_min", "odds_draw_max"),
    "away": ("away_quote", "odds_away_min", "odds_away_max"),
    "over": ("over_25_quote", "odds_over_min", "odds_over_max"),
    "under": ("under_25_quote", "odds_under_min", "odds_under_max"),
}
MARKETS = {name: key for key, name in strat.MARKET_FILTER_KEYS}
MAX_CELLS = 2000
_TTL = 3600.0
_MAX_TOKENS = 30
_STORE: Dict[str, Dict[str, Any]] = {}


class AutoError(ValueError):
    pass


# Zusatz-Parameter: (Metrik, Attr1, Operation, Attr2) — so auch als Vergleichs-Filter übernehmbar.
# 1X2-Märkte nur Heim-gegen-Gast-Vergleiche, Over/Under nur Summen (Offenheit des Spiels).
PARAMS_SIDE = (
    ("rating_diff", "rating_home", "-", "rating_away"),
    ("xg_glicko_diff", "xg_home_glicko", "-", "xg_away_glicko"),
    ("xg_form2_diff", "xg_form2_home", "-", "xg_form2_away"),
    ("power_diff", "power_home", "-", "power_away"),
    ("power_diff_venue", "power_home_venue", "-", "power_away_venue"),
    ("xg_ratio", "form2_avg_xg_home", "/", "form2_avg_xg_away"),
    ("xga_ratio", "form2_avg_xga_home", "/", "form2_avg_xga_away"),
    ("xg_ratio_venue", "hometeam_home_xg", "/", "awayteam_away_xg"),
    ("xga_ratio_venue", "hometeam_home_xga", "/", "awayteam_away_xga"),
    ("trend5_diff", "trend5_home", "-", "trend5_away"),
    ("finishing_diff", "finishing_home", "-", "finishing_away"),
    ("rest_diff", "rest_home", "-", "rest_away"),
)
PARAMS_TOTAL = (
    ("tempo_sum", "tempo_home", "+", "tempo_away"),
    ("tempo_sum_venue", "tempo_home_venue", "+", "tempo_away_venue"),
    ("xg_glicko_sum", "xg_home_glicko", "+", "xg_away_glicko"),
    ("xg_form2_sum", "xg_form2_home", "+", "xg_form2_away"),
    ("finishing_sum", "finishing_home", "+", "finishing_away"),
    ("defluck_sum", "defluck_home", "+", "defluck_away"),
)
PARAM_KEYS = tuple(p[0] for p in (*PARAMS_SIDE, *PARAMS_TOTAL))
_PARAM_DEF = {p[0]: p for p in (*PARAMS_SIDE, *PARAMS_TOTAL)}
BEST_MIN_N = 40  # erst ab so vielen Wetten suchen
_QUANTILES = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)


def _kind(market: str) -> str:
    return "side" if market in ("Home", "Draw", "Away") else "total"


def _sub(lst: Sequence[float]) -> Dict[str, Any]:
    n = len(lst)
    p = sum(lst)
    return {"n": n, "profit": round(p, 2), "roi": round(p / n * 100, 1) if n else None}


def _round_thr(v: float) -> float:
    return (round(v, 2) if abs(v) < 10 else round(v, 1)) + 0.0  # + 0.0: kein „-0.0“


def best_param(bets: Sequence[Tuple], split: str, kind: str) -> Optional[Dict[str, Any]]:
    """Zusatz-Parameter, der den Profit am stärksten verbessert.

    bets: (Datum, Profit, Quote, xROI, {Metrik: Wert}). Schwelle wird nur in der älteren Hälfte
    gesucht und in der neueren Hälfte geprüft — so sieht man, ob sie mehr als Zufall ist.
    """
    if len(bets) < BEST_MIN_N:
        return None
    h1 = [b for b in bets if b[0] < split]
    h2 = [b for b in bets if b[0] >= split]
    if len(h1) < 20 or len(h2) < 10:
        return None
    base_roi1 = sum(b[1] for b in h1) / len(h1)
    defs = PARAMS_SIDE if kind == "side" else PARAMS_TOTAL
    found = []
    for metric, *_ in defs:
        pairs = sorted((b[4][metric], b[1]) for b in h1 if b[4].get(metric) is not None)
        if len(pairs) < 20:
            continue
        vals = [v for v, _ in pairs]
        pref = [0.0]
        for _, p in pairs:
            pref.append(pref[-1] + p)
        tot = pref[-1]
        min_keep = max(10, int(len(h1) * 0.3))
        best = None
        for q in _QUANTILES:
            t = _round_thr(vals[int(len(vals) * q)])
            lo = bisect.bisect_left(vals, t)
            hi = bisect.bisect_right(vals, t)
            for op, n, prof in ((">=", len(vals) - lo, tot - pref[lo]), ("<=", hi, pref[hi])):
                # Gewinn gegenüber der Basis: (ROI Auswahl − ROI Basis) × Anzahl Wetten
                gain = prof - base_roi1 * n
                if n >= min_keep and (best is None or gain > best[2]):
                    best = (op, t, gain, n)
        if best and best[2] > 0:
            found.append((metric, *best))
    if not found:
        return None
    found.sort(key=lambda f: -f[3])

    def keep(b: Tuple, metric: str, op: str, t: float) -> bool:
        v = b[4].get(metric)
        return v is not None and (v >= t if op == ">=" else v <= t)

    metric, op, t, _prof, _n = found[0]
    _, a1, oper, a2 = _PARAM_DEF[metric]
    h2s = [b[1] for b in h2 if keep(b, metric, op, t)]
    h2b = [b[1] for b in h2]
    confirmed = len(h2s) >= 30 and sum(h2s) / len(h2s) > sum(h2b) / len(h2b)
    return {
        "confirmed": confirmed,
        "metric": metric,
        "label": strat.METRIC_DISPLAY_NAMES.get(metric, metric),
        "op": op,
        "value": t,
        "cmp": {"attr1": a1, "operation": oper, "attr2": a2, "comparison_operator": op, "comparison_value": t},
        "h1": _sub([b[1] for b in h1 if keep(b, metric, op, t)]),
        "h1_base": _sub([b[1] for b in h1]),
        "h2": _sub([b[1] for b in h2 if keep(b, metric, op, t)]),
        "h2_base": _sub([b[1] for b in h2]),
        "all": _sub([b[1] for b in bets if keep(b, metric, op, t)]),
        "others": [
            {"metric": m, "label": strat.METRIC_DISPLAY_NAMES.get(m, m), "op": o, "value": v, "h1_gain": round(p, 2)}
            for m, o, v, p, _ in found[1:4]
        ],
    }


def _bands(raw: Any) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for b in raw or []:
        try:
            lo, hi = float(b[0]), float(b[1])
        except (TypeError, ValueError, IndexError):
            raise AutoError(f"Ungültiges Band: {b!r}")
        if lo < 1.0 or hi <= lo or hi > 1000:
            raise AutoError(f"Ungültiges Band: {lo}–{hi}")
        out.append((lo, hi))
    out.sort()
    for (lo1, hi1), (lo2, _) in zip(out, out[1:]):
        if lo2 <= hi1:
            raise AutoError(f"Bänder überlappen: {lo1}–{hi1} und ab {lo2}")
    if not out:
        raise AutoError("Mindestens ein Band angeben.")
    return out


def _band_index(x: Optional[float], bands: Sequence[Tuple[float, float]]) -> Optional[int]:
    """Band, in das die Quote fällt. Lücken bis 0,01 (z. B. 1,305 zwischen 1,3 und 1,31)
    zählen zum unteren Band."""
    if x is None:
        return None
    idx = None
    for i, (lo, _) in enumerate(bands):
        if x >= lo - 1e-9:
            idx = i
        else:
            break
    if idx is None:
        return None
    return idx if x <= bands[idx][1] + 0.0099 else None


def _date(r: Dict[str, Any]) -> str:
    return str(r.get("date") or "")[:10]


def _metrics(bets: Sequence[Tuple[str, float, float, Optional[float]]], split: str) -> Dict[str, Any]:
    """bets: (Datum, Profit, Quote, xROI) — chronologisch sortiert."""
    n = len(bets)
    if not n:
        return {"n": 0}
    profit = sum(b[1] for b in bets)
    wins = sum(1 for b in bets if b[1] > 0)
    avg_odds = sum(b[2] for b in bets) / n
    xr = [b[3] for b in bets if b[3] is not None]
    eq = peak = dd = 0.0
    for b in bets:
        eq += b[1]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    h1 = [b[1] for b in bets if b[0] < split]
    h2 = [b[1] for b in bets if b[0] >= split]
    return {
        "n": n,
        "wins": wins,
        "win_rate": round(wins / n * 100, 1),
        "break_even": round(100 / avg_odds, 1) if avg_odds > 0 else None,
        "avg_odds": round(avg_odds, 3),
        "profit": round(profit, 2),
        "roi": round(profit / n * 100, 1),
        "xroi": round(sum(xr) / len(xr), 2) if xr else None,
        "max_dd": round(dd, 2),
        "n_h1": len(h1),
        "roi_h1": round(sum(h1) / len(h1) * 100, 1) if h1 else None,
        "n_h2": len(h2),
        "roi_h2": round(sum(h2) / len(h2) * 100, 1) if h2 else None,
        "first": bets[0][0],
        "last": bets[-1][0],
    }


def _cleanup() -> None:
    now = time.time()
    for k in [k for k, v in _STORE.items() if now - v["ts"] > _TTL]:
        _STORE.pop(k, None)
    while len(_STORE) > _MAX_TOKENS:
        _STORE.pop(min(_STORE, key=lambda k: _STORE[k]["ts"]), None)


def run(filters: Dict[str, Any], markets: Sequence[str], dims: Sequence[Dict[str, Any]], user_id: Any = None) -> Dict[str, Any]:
    markets = [m for m in markets if m in MARKETS]
    if not markets:
        raise AutoError("Mindestens einen Markt wählen.")
    if not dims or len(dims) > 2:
        raise AutoError("Eine oder zwei Quoten-Dimensionen wählen.")
    dd: List[Tuple[str, List[Tuple[float, float]]]] = []
    for d in dims:
        key = str(d.get("odds") or "")
        if key not in DIMS:
            raise AutoError(f"Unbekannte Quote: {key}")
        if key in [k for k, _ in dd]:
            raise AutoError("Dieselbe Quote zweimal gewählt.")
        dd.append((key, _bands(d.get("bands"))))
    n_cells = len(markets)
    for _, b in dd:
        n_cells *= len(b)
    if n_cells > MAX_CELLS:
        raise AutoError(f"Zu viele Kombinationen ({n_cells}, max. {MAX_CELLS}).")

    f = dict(filters or {})
    for key, _name in strat.MARKET_FILTER_KEYS:
        f[key] = False
    for m in markets:
        f[MARKETS[m]] = True
    for key, _ in dd:
        _, kmin, kmax = DIMS[key]
        f[kmin] = ""
        f[kmax] = ""

    buf: List[Dict[str, Any]] = []
    res = web_strat.analyze(f, limit_results=1, skip_upcoming=True, collect_results_out=buf)
    if not res.get("ok"):
        raise AutoError(res.get("error") or "Analyse fehlgeschlagen.")

    m_index = {m: i for i, m in enumerate(markets)}
    kind_params = [PARAMS_SIDE if _kind(m) == "side" else PARAMS_TOTAL for m in markets]
    cells: Dict[Tuple[int, ...], List[Tuple]] = {}
    bets: List[Tuple] = []
    outside = 0
    for r in buf:
        mi = m_index.get(r.get("market"))
        profit = r.get("profit")
        odds = r.get("odds")
        if mi is None or profit is None or odds is None:
            continue
        idx: List[int] = [mi]
        for key, bands in dd:
            bi = _band_index(r.get(DIMS[key][0]), bands)
            if bi is None:
                break
            idx.append(bi)
        else:
            cell = tuple(idx)
            vals = {k[0]: strat._metric_value(r, k[0]) for k in kind_params[mi]}
            bets.append((cell, _date(r), float(profit), float(odds), r.get("xroi_pct"), vals))
            continue
        outside += 1
    bets.sort(key=lambda b: b[1])
    dates = [b[1] for b in bets]
    split = dates[len(dates) // 2] if dates else ""
    for b in bets:
        cells.setdefault(b[0], []).append(b[1:])

    def agg(select) -> List[Dict[str, Any]]:
        groups: Dict[Tuple[int, ...], List[Tuple[str, float, float, Optional[float]]]] = {}
        for cell, lst in cells.items():
            groups.setdefault(select(cell), []).extend(lst)
        out = []
        for key, lst in groups.items():
            lst.sort(key=lambda b: b[0])
            row = {"key": list(key), **_metrics(lst, split)}
            row["best"] = best_param(lst, split, _kind(markets[key[0]]))
            out.append(row)
        out.sort(key=lambda r: r["key"])
        return out

    token = secrets.token_urlsafe(12)
    _cleanup()
    _STORE[token] = {"ts": time.time(), "user": user_id, "bets": bets, "split": split, "markets": markets}

    by_dim = [agg(lambda c, i=i: (c[0], c[i + 1])) for i in range(len(dd))]
    return {
        "ok": True,
        "token": token,
        "markets": markets,
        "odds_type": f.get("odds_type") or "closing",
        "dims": [{"odds": k, "bands": [list(b) for b in bands]} for k, bands in dd],
        "split_date": split,
        "total": _metrics([b[1:] for b in bets], split),
        "outside": outside,
        "cells": agg(lambda c: c),
        "by_dim": by_dim,
        "by_market": agg(lambda c: (c[0],)),
    }


def group(token: str, cells: Sequence[Sequence[int]], user_id: Any = None) -> Dict[str, Any]:
    entry = _STORE.get(str(token or ""))
    if not entry or entry.get("user") != user_id:
        raise AutoError("Ergebnis abgelaufen — bitte neu berechnen.")
    entry["ts"] = time.time()
    want = {tuple(int(x) for x in c) for c in cells or []}
    if not want:
        raise AutoError("Keine Zellen gewählt.")
    lst = [b[1:] for b in entry["bets"] if b[0] in want]
    kinds = {_kind(entry["markets"][c[0]]) for c in want if c[0] < len(entry["markets"])}
    best = best_param(lst, entry["split"], kinds.pop()) if len(kinds) == 1 else None
    return {"ok": True, **_metrics(lst, entry["split"]), "best": best}
