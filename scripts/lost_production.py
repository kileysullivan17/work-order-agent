"""Builds data/turbines.csv: lost production per turbine from the Hill of Towie open dataset.

Lost production is the gap between a turbine's actual output and its expected output at the
same wind speed, over normal-operation records only, so downtime is not counted. Expected
output comes from the turbine's own power curve in a baseline period.

The raw ten-minute files stay outside the repository; pass their folder as an argument:

    uv run python scripts/lost_production.py <cache folder>

Source: Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0).
Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, CC BY 4.0.
"""

import math
import sys
from pathlib import Path

import pandas as pd

WIND_SPEED = "wtc_AcWindSp_mean"
POWER = "wtc_ActPower_mean"
TIME_ON = "wtc_ScInOper_timeon"

NORMAL_OPERATION_SECONDS = 590  # of the 600 seconds in a ten-minute record
HOURS_PER_RECORD = 1 / 6

COLUMNS = [
    "turbine_id",
    "baseline_from",
    "baseline_to",
    "assessed_from",
    "assessed_to",
    "records_assessed",
    "expected_mwh",
    "actual_mwh",
    "lost_mwh",
    "lost_pct",
    "farm_curve_lost_pct",
]


def normal_operation(rows: pd.DataFrame) -> pd.DataFrame:
    """Records where the turbine ran for the whole ten minutes and both readings exist."""
    keep = (
        (rows[TIME_ON] >= NORMAL_OPERATION_SECONDS)
        & rows[WIND_SPEED].notna()
        & rows[POWER].notna()
        & (rows[WIND_SPEED] >= 0)
    )
    return rows[keep]


def bin_centre(wind_speed: pd.Series, bin_w: float) -> pd.Series:
    return ((wind_speed // bin_w) * bin_w + bin_w / 2).round(6)


def power_curve(rows: pd.DataFrame, bin_w: float = 0.5, min_n: int = 10) -> pd.Series:
    """Mean power in each wind-speed bin, indexed by bin centre.

    Bins with fewer than min_n normal-operation records are left out.
    """
    rows = normal_operation(rows)
    grouped = rows[POWER].groupby(bin_centre(rows[WIND_SPEED], bin_w))
    curve = grouped.mean()[grouped.count() >= min_n]
    curve.index.name = "bin_centre"
    return curve


def lost_production(
    baseline: pd.DataFrame, assessed: pd.DataFrame, bin_w: float = 0.5, min_n: int = 10
) -> dict:
    """Expected minus actual output over the assessed normal-operation records.

    Expected power for each record is the baseline curve's value for its wind-speed bin.
    Records in a bin the baseline curve does not cover are dropped and counted, never
    treated as zero. With nothing left to assess, the figures are None.
    """
    curve = power_curve(baseline, bin_w, min_n)
    rows = normal_operation(assessed)
    bins = bin_centre(rows[WIND_SPEED], bin_w)
    expected_kw = bins.map(curve)
    covered = expected_kw.notna()

    n_assessed = int(covered.sum())
    n_dropped = int((~covered).sum())
    result = {
        "records_assessed": n_assessed,
        "records_dropped": n_dropped,
        "bins_dropped": int(bins[~covered].nunique()),
        "coverage_pct": 100 * n_assessed / len(rows) if len(rows) else None,
        "expected_mwh": None,
        "actual_mwh": None,
        "lost_mwh": None,
        "lost_pct": None,
    }
    if n_assessed == 0:
        return result

    expected_mwh = float(expected_kw[covered].sum()) * HOURS_PER_RECORD / 1000
    actual_mwh = float(rows[POWER][covered].sum()) * HOURS_PER_RECORD / 1000
    lost_mwh = expected_mwh - actual_mwh
    result.update(
        expected_mwh=expected_mwh,
        actual_mwh=actual_mwh,
        lost_mwh=lost_mwh,
        lost_pct=100 * lost_mwh / expected_mwh if not math.isclose(expected_mwh, 0) else None,
    )
    return result


# Both periods fall before the first of the dataset's documented upgrade works, which began
# on one turbine on 2021-09-23 and ran across the farm until 2023-05-26, so all 21 turbines
# are in the same original configuration throughout. The baseline is a full calendar year,
# so every season's air density is in each turbine's curve.
BASELINE = ("2020-01-01", "2020-12-31")
ASSESSED = ("2021-01-01", "2021-09-22")

STATION_OFFSET = 2304509  # StationId = turbine number + offset (dataset data dictionary)
TURBINE_IDS = [f"T{n:02d}" for n in range(1, 22)]
OUTPUT = Path(__file__).parent.parent / "data" / "turbines.csv"


def load_ten_minute(cache_dir: Path) -> pd.DataFrame:
    """The cached ten-minute records, with a turbine_id column, one row per turbine and time."""
    parts = sorted(Path(cache_dir).glob("*_10min.pkl"))
    if not parts:
        raise SystemExit(f"no *_10min.pkl files in {cache_dir}")
    wanted = ["TimeStamp", "StationId", POWER, WIND_SPEED, TIME_ON]
    rows = pd.concat([pd.read_pickle(p)[wanted] for p in parts], ignore_index=True)
    rows["TimeStamp"] = pd.to_datetime(rows["TimeStamp"], format="ISO8601")
    number = rows["StationId"] - STATION_OFFSET
    rows = rows[number.between(1, 21)].copy()
    rows["turbine_id"] = (rows["StationId"] - STATION_OFFSET).map(lambda n: f"T{int(n):02d}")
    return rows.drop_duplicates(subset=["TimeStamp", "StationId"])


def in_period(rows: pd.DataFrame, period: tuple[str, str]) -> pd.DataFrame:
    """Records from the first day of the period to the end of its last day."""
    start = pd.Timestamp(period[0])
    end = pd.Timestamp(period[1]) + pd.Timedelta(days=1)
    return rows[(rows["TimeStamp"] >= start) & (rows["TimeStamp"] < end)]


def build_table(rows: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The committed table, and a coverage report that is printed but not committed."""
    baseline, assessed = in_period(rows, BASELINE), in_period(rows, ASSESSED)
    table, coverage = [], []
    for turbine_id in TURBINE_IDS:
        own_baseline = baseline[baseline["turbine_id"] == turbine_id]
        own_assessed = assessed[assessed["turbine_id"] == turbine_id]
        own = lost_production(own_baseline, own_assessed)
        farm = lost_production(baseline, own_assessed)
        if own["lost_pct"] is None or farm["lost_pct"] is None:
            raise SystemExit(f"{turbine_id}: no usable baseline curve; choose other periods")
        # Rounded first, so the table's own columns agree: lost = expected - actual.
        expected_mwh, actual_mwh = round(own["expected_mwh"], 1), round(own["actual_mwh"], 1)
        table.append(
            {
                "turbine_id": turbine_id,
                "baseline_from": BASELINE[0],
                "baseline_to": BASELINE[1],
                "assessed_from": ASSESSED[0],
                "assessed_to": ASSESSED[1],
                "records_assessed": own["records_assessed"],
                "expected_mwh": expected_mwh,
                "actual_mwh": actual_mwh,
                "lost_mwh": round(expected_mwh - actual_mwh, 1),
                "lost_pct": round(own["lost_pct"], 2),
                "farm_curve_lost_pct": round(farm["lost_pct"], 2),
            }
        )
        coverage.append(
            {
                "turbine_id": turbine_id,
                "baseline_records": len(normal_operation(own_baseline)),
                "records_dropped": own["records_dropped"],
                "bins_dropped": own["bins_dropped"],
                "coverage_pct": round(own["coverage_pct"], 2),
            }
        )
    return pd.DataFrame(table, columns=COLUMNS), pd.DataFrame(coverage)


def main(argv: list[str]) -> None:
    if len(argv) != 2:
        raise SystemExit("usage: lost_production.py <folder holding the cached *_10min.pkl files>")
    table, coverage = build_table(load_ten_minute(Path(argv[1])))
    table.to_csv(OUTPUT, index=False, lineterminator="\n")
    print(table.to_string(index=False))
    print("\nCoverage (assessed records in a wind-speed bin with no baseline curve are dropped):")
    print(coverage.to_string(index=False))
    print(f"\nWrote {OUTPUT}")


if __name__ == "__main__":
    main(sys.argv)
