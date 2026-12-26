# Source data

`XAUUSD_H1.csv` is the supplied headerless OHLCV file. Columns are timestamp, open, high, low, close, and volume. The supplied file does not specify timezone or vendor volume semantics.

Before publishing the raw CSV in a public GitHub repository, verify that the data provider's terms permit redistribution. The root `.gitignore` excludes `data/*.csv` by default. If redistribution is permitted, remove that ignore rule or explicitly force-add the file.

## SPX500_H1.csv (not committed)

S&P 500 CFD from the MT5 broker history (Elev8 demo), 2016-01 to 2026-12, broker time. Used by notebook 08. Rebuild it from the MT5 folder `Bases/<server>/history/SPX500`:

```bash
python scripts/hcc_to_h1.py <folder with the .hcc files> data/SPX500_H1.csv
```

The rebuilt days match the broker's own D1 bars on all 2,825 days. Twenty M1 bars with bad prices (14-23 Nov 2017) are repaired.
