# BEA-Analysis

Analyze the most recent GDP data to establish the fastest growing counties and regions for US manufacturing.

`src/bea_top_counties.py` ranks the **top 5 U.S. counties** for **durable goods manufacturing** (BEA LineCode 12) growth over 5-, 10-, 15-, and max-year windows, using both **CAGDP2** (current-dollar GDP) and **CAGDP9** (real GDP). Output is an Excel workbook and a Markdown report.

## One-time setup

```bash
pip install -r requirements.txt
```

## Data layout

Download the BEA bulk ZIPs and unzip them into `data/` like this:

```
BEA-Analysis/
├── data/
│   ├── CAGDP2/      # unzipped contents of the CAGDP2 archive
│   └── CAGDP9/      # unzipped contents of the CAGDP9 archive
└── ...
```

Sources (free, no API key):
- CAGDP2 — https://apps.bea.gov/regional/zip/CAGDP2.zip
- CAGDP9 — https://apps.bea.gov/regional/zip/CAGDP9.zip

The `data/` and `output/` folders are gitignored so you won't hit the 25 MB push limit again.

## Run

```bash
python src/bea_top_counties.py
```

With custom paths or a different size floor:

```bash
python src/bea_top_counties.py \
    --cagdp2-dir data/CAGDP2 \
    --cagdp9-dir data/CAGDP9 \
    --output-dir output \
    --min-size 50 \
    --windows 5 10 15 max
```

## Output

Written to `output/`:

- `bea_top_counties_YYYYMMDD.xlsx` — one sheet per (dataset × window) plus a Summary sheet with row counts and filter diagnostics.
- `bea_top_counties_YYYYMMDD.md` — human-readable report with one table per window.

Each ranking shows Rank, County/State, CAGR %, start/end value ($M), and absolute growth ($M).

## Methodology notes

- **Durable goods** = BEA LineCode 12. Counties = 5-digit GeoFIPS not ending in `000` (which are state rollups) and excluding 998xx/999xx BEA aggregations.
- **Ranking metric**: compound annual growth rate between the endpoint years.
- **Size floor**: counties must have ≥ `--min-size` (default $50M) in **both** endpoint years. Prevents small-base distortion (e.g. $1M → $5M = 400%).
- **Suppressed values** (`(D)`, `(NA)`, `(L)`) are treated as missing.
- **Max window**: start year is the earliest year with ≥ 80% county coverage in the dataset.
- CAGDP2 reports current dollars; CAGDP9 reports chained (real) dollars. Both are in millions as published by BEA.
