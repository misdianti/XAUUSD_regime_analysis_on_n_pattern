"""N-pattern H1 engine from notebooks 06/07, wrapped so it can run on any instrument.

Pattern, regime, fill and exit rules are unchanged. Bearish N (notebook 01) is included as a separate setup type.
Notebook 08 checks that this module reproduces the published gold results.
"""
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

WIDTHS, RRS = [2, 3, 4, 5], [2.0, 2.5, 3.0, 3.5, 4.0]
ENTRY_BUF = SL_BUF = 0.05
RANGE_TOL, EXPIRY = 0.50, 20
MATCH = {"bullish": "Bullish", "bearish": "Bearish", "ranging": "Sideways"}


class Market:
    def __init__(self, path, spread, slip, units, day_shift_hours=0):
        """spread/slip in price units; units = quantity held by 0.01 lot; day shift aligns bars to broker days."""
        d = pd.read_csv(path, header=None).iloc[:, :5]
        d.columns = ["Date", "Open", "High", "Low", "Close"]
        d["Date"] = pd.to_datetime(d.Date)
        d = d.dropna().sort_values("Date").drop_duplicates("Date").set_index("Date")
        self.d, self.spread, self.slip, self.units = d, spread, slip, units
        self.O, self.H, self.L, self.C = (d[c].to_numpy(float) for c in d)
        self.idx, self.n, self.year = d.index, len(d), d.index.year.to_numpy()
        pc = d.Close.shift(1)
        tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
        self.atr = tr.rolling(14, min_periods=14).mean().to_numpy()
        ema = lambda n: d.Close.ewm(span=n, adjust=False, min_periods=n).mean()
        wil = lambda s: s.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
        up, dn = d.High.diff(), -d.Low.diff()
        pdi = 100 * wil(pd.Series(np.where((up > dn) & (up > 0), up, 0.0), d.index)) / wil(tr)
        mdi = 100 * wil(pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), d.index)) / wil(tr)
        adx, e50, e200 = wil(100 * (pdi - mdi).abs() / (pdi + mdi)), ema(50), ema(200)
        self.regime = np.select([adx < 20, (adx >= 20) & (e50 > e200), (adx >= 20) & (e50 < e200)],
                                ["Sideways", "Bullish", "Bearish"], default="Unclassified")
        day = (d.index + pd.Timedelta(hours=day_shift_hours)).normalize()
        d1 = d.Close.groupby(day).last()
        sma = d1.rolling(50).mean()
        # Verdict of the last completed day only.
        self.sma_ok = ((d1 > sma).where(sma.notna()).shift(1).reindex(day) == 1).to_numpy()
        self.setups = {w: self._setups(w) for w in WIDTHS}

    def _pivots(self, w):
        hw, lw = (sliding_window_view(x, 2 * w + 1) for x in (self.H, self.L))
        ch, cl = hw[:, w], lw[:, w]
        ih = (ch >= hw.max(1)) & ~(hw[:, w + 1:] == ch[:, None]).any(1)
        il = (cl <= lw.min(1)) & ~(lw[:, w + 1:] == cl[:, None]).any(1)
        pts = []
        for o in np.flatnonzero(ih | il):
            if ih[o]: pts.append(("H", int(o) + 2 * w, float(ch[o])))
            if il[o]: pts.append(("L", int(o) + 2 * w, float(cl[o])))
        return sorted(pts, key=lambda p: (p[1], p[0]))

    def _setups(self, w):
        p, out = self._pivots(w), []
        for k in range(2, len(p)):
            types, i = "".join(x[0] for x in p[k - 2:k + 1]), p[k][1]
            a, (p1, p2, p3) = self.atr[i], (x[2] for x in p[k - 2:k + 1])
            if not (np.isfinite(a) and a > 0):
                continue
            if types == "LHL" and p1 < p3 < p2:
                out.append((i, "bullish", [("long", p2 + ENTRY_BUF * a, p3 - SL_BUF * a)]))
            if types == "HLH" and p2 < p3 < p1:
                out.append((i, "bearish", [("short", p2 - ENTRY_BUF * a, p3 + SL_BUF * a)]))
            if k >= 3 and p[k - 3][0] != p[k - 2][0] and types in ("LHL", "HLH"):
                hi = [x[2] for x in p[k - 3:k + 1] if x[0] == "H"]
                lo = [x[2] for x in p[k - 3:k + 1] if x[0] == "L"]
                if abs(hi[1] - hi[0]) <= RANGE_TOL * a and abs(lo[1] - lo[0]) <= RANGE_TOL * a and max(hi) > min(lo):
                    out.append((i, "ranging", [("long", max(hi) + ENTRY_BUF * a, min(lo) - SL_BUF * a),
                                               ("short", min(lo) - ENTRY_BUF * a, max(hi) + SL_BUF * a)]))
        return out

    def fills(self, w, kinds=("bullish", "ranging"), long_only=True, matched=True, sma=True, spread=None, min_stop=0.0):
        """min_stop: widen the stop to at least this many ATR (signal bar) from the order price; 0 = original rule."""
        sp, out = self.spread if spread is None else spread, []
        for i, kind, orders in self.setups[w]:
            if kind not in kinds or i + 1 >= self.n or (matched and self.regime[i] != MATCH[kind]) or (sma and not self.sma_ok[i]):
                continue
            hits = []
            for side, e, sl in orders:
                long = side == "long"
                if long_only and not long:
                    continue
                far = min_stop * self.atr[i]
                sl = min(sl, e - far) if long else max(sl, e + far)
                a = i + 1; b = min(self.n, a + EXPIRY)
                for k in np.flatnonzero((self.H[a:b] + sp >= e) if long else (self.L[a:b] <= e)):
                    j = a + int(k); op = self.O[j] + (sp if long else 0)
                    px = max(e, op) if long else min(e, op)
                    if (px > sl) if long else (px < sl):
                        hits.append(dict(i=j, side=side, entry=px, sl=sl, gap=abs(e - op)))
                        break
            if hits:
                first = min(h["i"] for h in hits)
                same = sorted((h for h in hits if h["i"] == first), key=lambda h: h["gap"])
                out.append({**same[0], "ambiguous": len(same) > 1, "signal_i": i, "setup": kind, "swing": w})
        return out

    def exit(self, f, rr, sp):
        long, i, e, sl = f["side"] == "long", f["i"], f["entry"], f["sl"]
        tp = e + rr * (e - sl)
        if f["ambiguous"]:
            return i, sl, "SL"
        a, size = i, 256
        while a < self.n:
            b = min(self.n, a + size)
            s = (self.L[a:b] <= sl) if long else (self.H[a:b] + sp >= sl)
            t = (self.H[a:b] >= tp) if long else (self.L[a:b] + sp <= tp)
            k = np.flatnonzero(s | t)
            if len(k):
                j, stop = a + int(k[0]), s[k[0]]
                lv, op = (sl if stop else tp), self.O[j] + (0 if long else sp)
                if j > i:                        # gap through the level fills at the open
                    lv = min(lv, op) if stop == long else max(lv, op)
                return j, lv, "SL" if stop else "TP"
            a, size = b, size * 4
        return self.n - 1, self.C[-1] + (0 if long else sp), "OPEN_AT_END"

    def run(self, fills, rr=None, spread=None, slip=None):
        """One position in total. R and USD are after spread and slippage (entry, and exit on stops)."""
        sp = self.spread if spread is None else spread
        sl_ = self.slip if slip is None else slip
        busy, out = -1, []
        for f in sorted(fills, key=lambda f: (f["i"], f["gap"], f["signal_i"])):
            if f["signal_i"] <= busy:
                continue
            r = rr or f["rr"]
            j, px, res = self.exit(f, r, sp)
            busy, risk = j, abs(f["entry"] - f["sl"])
            pts = (px - f["entry"]) * (1 if f["side"] == "long" else -1) - sl_ * (1 + (res == "SL"))
            nights = (self.idx[j].normalize() - self.idx[f["i"]].normalize()).days
            out.append(dict(setup=f["setup"], side=f["side"], swing=f["swing"], rr=r, signal_date=self.idx[f["signal_i"]],
                            entry_date=self.idx[f["i"]], entry=f["entry"], sl=f["sl"], exit_date=self.idx[j], exit=px, result=res,
                            nights=nights, risk=risk, points=pts, R=pts / risk, usd=pts * self.units,
                            entry_i=f["i"], risk_atr=risk / self.atr[f["i"] - 1]))
        return pd.DataFrame(out).sort_values(["exit_date", "entry_date"]).reset_index(drop=True)


def stats(t):
    if len(t) < 2:
        return {"Trades": len(t)}
    dd = lambda c: min(0, (t[c].cumsum() - t[c].cumsum().cummax().clip(lower=0)).min())
    streak = best = 0
    for r in t.R:
        streak = streak + 1 if r < 0 else 0
        best = max(best, streak)
    return {"Trades": len(t), "Win %": 100 * (t.R > 0).mean(), "Net R": t.R.sum(), "Avg R": t.R.mean(),
            "PF": t.R[t.R > 0].sum() / -t.R[t.R < 0].sum(), "t-stat": t.R.mean() / (t.R.std() / len(t) ** .5),
            "Max DD R": dd("R"), "Net USD": t.usd.sum(), "Max DD USD": dd("usd"), "Losing streak": best}
