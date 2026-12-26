"""Build data/SPX500_H1.csv from MetaTrader 5 M1 history files (<year>.hcc). Read-only on the source.

Usage: python scripts/hcc_to_h1.py <folder with the .hcc files> data/SPX500_H1.csv
Output columns (no header): Date, Open, High, Low, Close, Volume, median M1 spread in broker points.

File layout (reverse engineered): one block per trading day, made of contiguous 60-byte MqlRates records.
The FIRST record of each block is the day's D1 bar, stamped 00:00; the rest are M1 bars. The D1 bar must not
leak into the 00:00 hour, so it is removed here and used to check the M1 aggregation instead.
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

REC = np.dtype([("t", "<i8"), ("Open", "<f8"), ("High", "<f8"), ("Low", "<f8"), ("Close", "<f8"),
                ("Volume", "<i8"), ("Spread", "<i4"), ("real", "<i8")])
assert REC.itemsize == 60
PX = ["Open", "High", "Low", "Close"]
AGG = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}


def read_year(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    b, year = path.read_bytes(), int(path.stem)
    lo, hi = (int(pd.Timestamp(f"{y}-01-01").timestamp()) for y in (year, year + 1))
    parts = []
    for a in range(REC.itemsize):
        r = np.frombuffer(b, REC, count=(len(b) - a) // REC.itemsize, offset=a)
        with np.errstate(all="ignore"):
            k = np.flatnonzero((r["t"] >= lo) & (r["t"] < hi) & (r["t"] % 60 == 0)
                               & (r["Low"] > 1) & (r["High"] < 1e6) & (r["High"] >= r["Low"]))
        parts.append(pd.DataFrame({**{c: r[c][k] for c in REC.names}, "off": k * REC.itemsize + a}))
    d = pd.concat(parts).sort_values("off")
    d["block"] = (d.off.diff() != REC.itemsize).cumsum()
    d = d[d.groupby("block").t.transform("size") > 10]
    first = ~d.block.duplicated()
    assert (d.loc[first, "t"] % 86400 == 0).all(), "block does not start with a D1 bar"
    # Rewritten days appear more than once: keep the last block written for each day.
    d["day"] = d.t // 86400
    d = d[d.block == d.groupby("day").block.transform("max")]
    first = ~d.block.duplicated()
    return d[first], d[~first]


if __name__ == "__main__":
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    years = [read_year(p) for p in sorted(src.glob("*.hcc"))]
    d1, m1 = (pd.concat(x) for x in zip(*years))
    for d in (d1, m1):
        d.index = pd.to_datetime(d.t, unit="s")
    m1 = m1.sort_index(); d1 = d1.sort_index()
    assert m1.index.is_unique and d1.index.is_unique

    # Check: M1 rebuilt into days must equal the broker's own D1 bars.
    day = m1.resample("1D").agg(AGG).dropna(subset=["Open"])
    assert day.index.equals(d1.index)
    diff = (day[PX] - d1[PX]).abs().max(axis=1)
    print(f"days {len(day)} | not equal to broker D1: {(diff > .051).sum()} | "
          f"volume mismatch: {(day.Volume != d1.Volume).sum()}")
    print(pd.concat([day[PX], d1[PX].add_suffix("_D1")], axis=1)[diff > .051].to_string())

    # Bad ticks: a price more than 5% away from the centred 11-bar median close.
    med = m1.Close.rolling(11, center=True, min_periods=1).median()
    bad = m1[PX].sub(med, axis=0).abs().div(med, axis=0) > .05
    print("M1 bars with bad prices:", int(bad.any(axis=1).sum())); print(m1.loc[bad.any(axis=1), PX].to_string())
    p = m1[PX].mask(bad)
    m1 = m1[~p.isna().all(axis=1)].copy(); p = p.loc[m1.index]
    m1["Open"] = p.Open.fillna(p.Close).fillna(p.High).fillna(p.Low)
    m1["Close"] = p.Close.fillna(m1.Open)
    m1["High"] = np.fmax(p.High, m1[["Open", "Close"]].max(axis=1))
    m1["Low"] = np.fmin(p.Low, m1[["Open", "Close"]].min(axis=1))

    h1 = m1.resample("1h").agg({**AGG, "Spread": "median"}).dropna(subset=["Open"])
    h1.to_csv(dst, header=False, date_format="%Y-%m-%d %H:%M", float_format="%.10g")
    print("H1 bars", len(h1), h1.index[0], h1.index[-1])
