"""Over-2,5/3,5/4,5-Prognose je Liga.

Kombiniert zwei Schätzungen zu je 50 %:
  1. Quote (empirisch): Over-Anteil der aktuellen Saison, neuere Spiele stärker
     gewichtet (Halbwertszeit HALF_LIFE Spiele), aufgefüllt mit K „Vorjahres-Spielen“
     (Shrinkage) — früh in der Saison zählen die Vorjahre, später die aktuelle Saison.
  2. Modell: erwartete Tore λ (Tore bei 6 gedeckelt, mit xG gemischt wenn vorhanden,
     ebenso mit den Vorjahren geshrinkt), daraus Poisson — oder negative Binomial,
     wenn die Liga stärker streut als Poisson (Varianz > Mittelwert).
Dazu ein 90-%-Bereich (Wilson) mit der effektiven Stichprobe.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

K = 60.0            # Gewicht der Vorjahre in „Spielen“ (per Backtest gewählt)
HALF_LIFE = 60.0    # Spiele, nach denen ein Spiel nur noch halb zählt
GOAL_CAP = 6        # Ausreisser (7:1) dämpfen
MIN_XG_GAMES = 5    # ab so vielen Spielen mit xG wird xG beigemischt
Z90 = 1.645
LINES = (2.5, 3.5, 4.5)


def _weights(n: int) -> List[float]:
    return [0.5 ** (i / HALF_LIFE) for i in range(n)]


def _wmean(vals: Sequence[float], w: Sequence[float]) -> Optional[float]:
    s = sum(w)
    return sum(v * x for v, x in zip(vals, w)) / s if s > 0 else None


def _cdf(k: int, lam: float, disp: float) -> float:
    """P(X <= k) — Poisson, bei Überstreuung negative Binomial (gleicher Mittelwert)."""
    if lam <= 0:
        return 1.0
    if disp > 1.05:
        r = lam / (disp - 1.0)
        p = r / (r + lam)
        total, pmf = 0.0, p ** r
        for x in range(k + 1):
            if x > 0:
                pmf *= (x - 1 + r) / x * (1 - p)
            total += pmf
        return min(total, 1.0)
    total, pmf = 0.0, math.exp(-lam)
    for x in range(k + 1):
        if x > 0:
            pmf *= lam / x
        total += pmf
    return min(total, 1.0)


def _wilson(p: float, n: float) -> Tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    z2 = Z90 * Z90
    den = 1 + z2 / n
    mid = (p + z2 / (2 * n)) / den
    half = Z90 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def forecast(
    cur_totals: Sequence[float],
    cur_xg: Sequence[Optional[float]],
    hist_seasons: Sequence[Sequence[float]],
) -> Dict[str, Any]:
    """cur_totals/cur_xg: aktuelle Saison, neuestes Spiel zuerst. hist_seasons: Tore je Vorjahr."""
    n = len(cur_totals)
    hist_seasons = [list(s) for s in hist_seasons if s]
    hist_all = [t for s in hist_seasons for t in s]
    if not n and not hist_all:
        return {}
    w = _weights(n)
    W = sum(w)
    k = K if hist_all else 0.0

    # erwartete Tore
    capped = [min(t, GOAL_CAP) for t in cur_totals]
    lam_goals = _wmean(capped, w)
    xg_pairs = [(x, wi) for x, wi in zip(cur_xg, w) if x is not None]
    lam_xg = _wmean([x for x, _ in xg_pairs], [wi for _, wi in xg_pairs]) if len(xg_pairs) >= MIN_XG_GAMES else None
    lam_cur = None
    if lam_goals is not None:
        lam_cur = (lam_goals + lam_xg) / 2 if lam_xg is not None else lam_goals
    lam_hist = sum(min(t, GOAL_CAP) for t in hist_all) / len(hist_all) if hist_all else None
    if lam_cur is None:
        lam = lam_hist
    elif lam_hist is None:
        lam = lam_cur
    else:
        lam = (W * lam_cur + k * lam_hist) / (W + k)

    # Streuung (Varianz/Mittelwert) über alle Spiele, Ausreisser bei 8 gedeckelt
    pool = [min(t, 8) for t in list(cur_totals) + hist_all]
    disp = 1.0
    if len(pool) >= 30:
        m = sum(pool) / len(pool)
        var = sum((t - m) ** 2 for t in pool) / (len(pool) - 1)
        disp = var / m if m > 0 else 1.0

    out: Dict[str, Any] = {
        "fc_lambda": round(lam, 2) if lam is not None else None,
        "fc_disp": round(disp, 2),
        "fc_xg": lam_xg is not None,
        "fc_n": n,
        "fc_n_eff": round(W + k, 1),
    }
    for line in LINES:
        key = str(line).replace(".", "")
        hist_rate = (
            sum(sum(1 for t in s if t > line) / len(s) for s in hist_seasons) / len(hist_seasons)
            if hist_seasons else None
        )
        over_w = sum(wi for t, wi in zip(cur_totals, w) if t > line)
        if hist_rate is not None:
            p_emp = (over_w + k * hist_rate) / (W + k)
        else:
            p_emp = over_w / W if W > 0 else None
        p_mod = 1.0 - _cdf(int(math.floor(line)), lam, disp) if lam is not None else None
        parts = [p for p in (p_emp, p_mod) if p is not None]
        if not parts:
            continue
        p = sum(parts) / len(parts)
        lo, hi = _wilson(p, W + k)
        out[f"prog{key}"] = round(p * 100, 1)
        out[f"prog{key}_lo"] = round(lo * 100, 1)
        out[f"prog{key}_hi"] = round(hi * 100, 1)
        out[f"prog{key}_emp"] = round(p_emp * 100, 1) if p_emp is not None else None
        out[f"prog{key}_mod"] = round(p_mod * 100, 1) if p_mod is not None else None
    return out
