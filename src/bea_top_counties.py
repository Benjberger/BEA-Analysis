"""Rank the top 5 US counties for durable-goods manufacturing growth.

Reads BEA county-level GDP-by-industry CSVs (CAGDP2 current-dollar and
CAGDP9 real GDP), filters to LineCode 12 (Durable goods manufacturing),
and ranks counties by compound annual growth rate (CAGR) over 5, 10, 15,
and max-year windows. Emits an Excel workbook and a Markdown report.

Usage:
    python src/bea_top_counties.py \\
        --cagdp2-dir data/CAGDP2 \\
        --cagdp9-dir data/CAGDP9 \\
        --output-dir output \\
        --min-size 50
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

import pandas as pd

DURABLE_GOODS_LINECODE = 12
SUPPRESSED_TOKENS = {"(D)", "(NA)", "(L)", "(NM)", "*", "", "NA"}
DEFAULT_WINDOWS = ["5", "10", "15", "max"]


def find_dataset_csv(directory: Path, dataset: str) -> list[Path]:
    """Return the ALL_AREAS csv if present, else all per-state CSVs."""
    if not directory.exists():
        raise FileNotFoundError(
            f"{dataset} directory not found: {directory}. "
            f"Unzip the BEA {dataset} archive into this folder."
        )
    all_areas = sorted(directory.glob(f"*{dataset}*ALL_AREAS*.csv"))
    if all_areas:
        return all_areas[:1]
    per_state = sorted(p for p in directory.glob(f"*{dataset}*.csv") if "ALL_AREAS" not in p.name.upper())
    if not per_state:
        per_state = sorted(directory.glob("*.csv"))
    if not per_state:
        raise FileNotFoundError(f"No CSVs found in {directory}")
    return per_state


def load_dataset(directory: Path, dataset: str) -> pd.DataFrame:
    """Load a BEA dataset and return a long-form DataFrame filtered to counties and durable goods."""
    files = find_dataset_csv(directory, dataset)
    frames: list[pd.DataFrame] = []
    for f in files:
        df = pd.read_csv(f, dtype=str, encoding="latin-1", low_memory=False)
        frames.append(df)
    raw = pd.concat(frames, ignore_index=True)

    raw["GeoFIPS"] = raw["GeoFIPS"].astype(str).str.strip().str.strip('"').str.strip()
    raw["LineCode"] = pd.to_numeric(raw["LineCode"], errors="coerce")

    durable = raw[raw["LineCode"] == DURABLE_GOODS_LINECODE].copy()

    counties = durable[
        durable["GeoFIPS"].str.fullmatch(r"\d{5}")
        & ~durable["GeoFIPS"].str.endswith("000")
        & ~durable["GeoFIPS"].str.startswith("998")
        & ~durable["GeoFIPS"].str.startswith("999")
    ].copy()

    year_cols = [c for c in counties.columns if re.fullmatch(r"\d{4}", str(c))]
    if not year_cols:
        raise ValueError(f"No year columns detected in {dataset}")

    id_cols = ["GeoFIPS", "GeoName", "LineCode", "Description", "Unit"]
    id_cols = [c for c in id_cols if c in counties.columns]
    long = counties.melt(id_vars=id_cols, value_vars=year_cols, var_name="Year", value_name="Value")
    long["Year"] = long["Year"].astype(int)
    long["Value"] = long["Value"].where(~long["Value"].isin(SUPPRESSED_TOKENS))
    long["Value"] = pd.to_numeric(long["Value"], errors="coerce")
    return long


def pivot_wide(long: pd.DataFrame) -> pd.DataFrame:
    wide = long.pivot_table(index=["GeoFIPS", "GeoName"], columns="Year", values="Value", aggfunc="first")
    wide.columns = [int(c) for c in wide.columns]
    return wide.sort_index(axis=1)


def earliest_reliable_year(wide: pd.DataFrame, coverage: float = 0.8) -> int:
    """Earliest year where >= `coverage` fraction of counties have a non-null value."""
    coverage_by_year = wide.notna().mean(axis=0)
    eligible = coverage_by_year[coverage_by_year >= coverage].index
    if len(eligible) == 0:
        return int(wide.columns.min())
    return int(eligible.min())


def compute_window_ranking(
    wide: pd.DataFrame,
    start_year: int,
    end_year: int,
    min_size: float,
) -> tuple[pd.DataFrame, dict]:
    """Return top-5 counties by CAGR plus diagnostic counts."""
    if start_year not in wide.columns or end_year not in wide.columns:
        raise KeyError(f"Years {start_year} or {end_year} missing from dataset")

    subset = wide[[start_year, end_year]].copy()
    subset.columns = ["start", "end"]
    total = len(subset)

    subset = subset.dropna()
    positive = subset[(subset["start"] > 0) & (subset["end"] > 0)]
    sized = positive[(positive["start"] >= min_size) & (positive["end"] >= min_size)]

    n_years = end_year - start_year
    sized = sized.assign(
        cagr=(sized["end"] / sized["start"]) ** (1.0 / n_years) - 1.0,
        abs_growth=sized["end"] - sized["start"],
    )
    ranked = sized.sort_values("cagr", ascending=False).head(5).reset_index()
    ranked.insert(0, "Rank", range(1, len(ranked) + 1))

    diagnostics = {
        "total_counties": total,
        "with_both_years": len(subset),
        "positive_values": len(positive),
        "passed_size_floor": len(sized),
        "start_year": start_year,
        "end_year": end_year,
        "n_years": n_years,
    }
    return ranked, diagnostics


def format_ranking_for_output(ranked: pd.DataFrame) -> pd.DataFrame:
    out = ranked.copy()
    out = out.rename(
        columns={
            "GeoName": "County, State",
            "start": "Start Value ($M)",
            "end": "End Value ($M)",
            "cagr": "CAGR",
            "abs_growth": "Absolute Growth ($M)",
        }
    )
    out["CAGR %"] = (out["CAGR"] * 100).round(2)
    out["Start Value ($M)"] = out["Start Value ($M)"].round(1)
    out["End Value ($M)"] = out["End Value ($M)"].round(1)
    out["Absolute Growth ($M)"] = out["Absolute Growth ($M)"].round(1)
    cols = ["Rank", "GeoFIPS", "County, State", "CAGR %", "Start Value ($M)", "End Value ($M)", "Absolute Growth ($M)"]
    return out[cols]


def resolve_windows(
    wide: pd.DataFrame,
    window_specs: list[str],
) -> list[tuple[str, int, int]]:
    """Map window specs (e.g. '5', 'max') to (label, start_year, end_year) tuples."""
    latest = int(wide.columns.max())
    earliest = earliest_reliable_year(wide)
    available_years = set(int(c) for c in wide.columns)
    resolved = []
    for spec in window_specs:
        if spec == "max":
            start = earliest
            label = f"max ({start}-{latest})"
        else:
            n = int(spec)
            start = latest - n
            label = f"{n}yr"
            if start not in available_years:
                print(f"WARNING: {n}-year window requires year {start}, not in dataset. Skipping.", file=sys.stderr)
                continue
        resolved.append((label, start, latest))
    return resolved


def sheet_name(dataset: str, label: str) -> str:
    """Excel sheet names are capped at 31 chars."""
    short = label.split(" ")[0].replace("max", "max").replace("yr", "yr")
    name = f"{dataset}_{short}"
    return name[:31]


def analyze(dataset_name: str, directory: Path, windows: list[str], min_size: float):
    print(f"Loading {dataset_name} from {directory}...")
    long = load_dataset(directory, dataset_name)
    wide = pivot_wide(long)
    print(f"  {len(wide):,} counties with durable-goods rows; years {int(wide.columns.min())}-{int(wide.columns.max())}")

    resolved = resolve_windows(wide, windows)
    results = []
    for label, start, end in resolved:
        ranked, diag = compute_window_ranking(wide, start, end, min_size)
        print(
            f"  {dataset_name} {label}: {diag['passed_size_floor']:,}/{diag['total_counties']:,} counties "
            f"passed filters (floor=${min_size}M)"
        )
        results.append({"label": label, "start": start, "end": end, "ranked": ranked, "diagnostics": diag})
    return {"name": dataset_name, "wide": wide, "results": results}


def write_excel(analyses: list[dict], output_path: Path, min_size: float):
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        summary_rows = []
        for a in analyses:
            for r in a["results"]:
                d = r["diagnostics"]
                summary_rows.append({
                    "Dataset": a["name"],
                    "Window": r["label"],
                    "Start Year": d["start_year"],
                    "End Year": d["end_year"],
                    "Years": d["n_years"],
                    "Counties Total": d["total_counties"],
                    "With Both Years": d["with_both_years"],
                    "Positive Values": d["positive_values"],
                    "Passed Size Floor": d["passed_size_floor"],
                    "Size Floor ($M)": min_size,
                })
        pd.DataFrame(summary_rows).to_excel(writer, sheet_name="Summary", index=False)

        for a in analyses:
            for r in a["results"]:
                name = sheet_name(a["name"], r["label"])
                format_ranking_for_output(r["ranked"]).to_excel(writer, sheet_name=name, index=False)
    print(f"Wrote {output_path}")


def write_markdown(analyses: list[dict], output_path: Path, min_size: float):
    lines: list[str] = []
    lines.append("# BEA Durable-Goods Manufacturing: Top 5 County Growth")
    lines.append("")
    lines.append(f"_Generated {dt.date.today().isoformat()}_")
    lines.append("")
    lines.append(
        "Rankings use compound annual growth rate (CAGR) of durable-goods manufacturing "
        f"GDP (LineCode 12). Counties must have >= ${min_size:g}M in both endpoint years. "
        "Values are in millions of dollars as reported by BEA "
        "(current dollars for CAGDP2, chained dollars for CAGDP9)."
    )
    lines.append("")

    for a in analyses:
        title = "CAGDP2 (Current-dollar GDP)" if a["name"] == "CAGDP2" else "CAGDP9 (Real GDP, chained dollars)"
        lines.append(f"## {title}")
        lines.append("")
        for r in a["results"]:
            d = r["diagnostics"]
            lines.append(f"### {r['label']}  ({d['start_year']} -> {d['end_year']})")
            lines.append("")
            lines.append(
                f"_{d['passed_size_floor']:,} of {d['total_counties']:,} counties passed the size floor._"
            )
            lines.append("")
            df = format_ranking_for_output(r["ranked"])
            lines.append("| Rank | County, State | CAGR % | Start ($M) | End ($M) | Abs Growth ($M) |")
            lines.append("|---:|:---|---:|---:|---:|---:|")
            for _, row in df.iterrows():
                lines.append(
                    f"| {row['Rank']} | {row['County, State']} | {row['CAGR %']:.2f} | "
                    f"{row['Start Value ($M)']:,.1f} | {row['End Value ($M)']:,.1f} | "
                    f"{row['Absolute Growth ($M)']:,.1f} |"
                )
            lines.append("")
        lines.append("")
    output_path.write_text("\n".join(lines))
    print(f"Wrote {output_path}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cagdp2-dir", type=Path, default=Path("data/CAGDP2"))
    p.add_argument("--cagdp9-dir", type=Path, default=Path("data/CAGDP9"))
    p.add_argument("--output-dir", type=Path, default=Path("output"))
    p.add_argument("--min-size", type=float, default=50.0, help="Minimum $M in both endpoint years (default 50)")
    p.add_argument("--windows", nargs="+", default=DEFAULT_WINDOWS, help="Year windows, e.g. 5 10 15 max")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    analyses = []
    for name, directory in [("CAGDP2", args.cagdp2_dir), ("CAGDP9", args.cagdp9_dir)]:
        try:
            analyses.append(analyze(name, directory, args.windows, args.min_size))
        except FileNotFoundError as e:
            print(f"SKIPPING {name}: {e}", file=sys.stderr)

    if not analyses:
        print("No datasets could be loaded. Exiting.", file=sys.stderr)
        return 1

    stamp = dt.date.today().strftime("%Y%m%d")
    write_excel(analyses, args.output_dir / f"bea_top_counties_{stamp}.xlsx", args.min_size)
    write_markdown(analyses, args.output_dir / f"bea_top_counties_{stamp}.md", args.min_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
