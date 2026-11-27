import csv
from pathlib import Path

import pandas as pd
import pytest
from lost_production import COLUMNS, in_period, lost_production, power_curve

DATA = Path(__file__).parent.parent / "data" / "turbines.csv"

WIND_SPEEDS = [4.2, 6.2, 8.2, 10.2]
POWER_AT = {4.2: 200.0, 6.2: 700.0, 8.2: 1400.0, 10.2: 2000.0}


def records(power_factor=1.0, per_bin=12, timeon=600, wind_speeds=WIND_SPEEDS, power_at=None):
    """Ten-minute records for one turbine: per_bin records at each wind speed."""
    power_at = power_at or POWER_AT
    rows = [
        {
            "wtc_AcWindSp_mean": ws,
            "wtc_ActPower_mean": power_at[ws] * power_factor,
            "wtc_ScInOper_timeon": timeon,
        }
        for ws in wind_speeds
        for _ in range(per_bin)
    ]
    return pd.DataFrame(rows)


def test_power_curve_is_indexed_by_bin_centre():
    curve = power_curve(records())
    assert list(curve.index) == [4.25, 6.25, 8.25, 10.25]
    assert curve.loc[8.25] == pytest.approx(1400.0)


def test_power_curve_drops_bins_with_too_few_records():
    thin = records(per_bin=9, wind_speeds=[6.2])
    full = records(wind_speeds=[4.2, 8.2])
    curve = power_curve(pd.concat([thin, full]))
    assert list(curve.index) == [4.25, 8.25]


def test_turbine_identical_to_its_baseline_loses_nothing():
    result = lost_production(records(), records())
    assert result["lost_mwh"] == pytest.approx(0.0)
    assert result["lost_pct"] == pytest.approx(0.0)
    assert result["records_assessed"] == 48


def test_ten_percent_less_in_every_bin_loses_ten_percent():
    result = lost_production(records(), records(power_factor=0.9))
    assert result["lost_pct"] == pytest.approx(10.0)
    # 12 records in each bin, each one sixth of an hour, in kW: 4300 kW * 12 / 6 / 1000.
    assert result["expected_mwh"] == pytest.approx(8.6)
    assert result["actual_mwh"] == pytest.approx(7.74)
    assert result["lost_mwh"] == pytest.approx(0.86)


def test_turbine_that_outperforms_its_baseline_has_negative_lost_production():
    result = lost_production(records(), records(power_factor=1.05))
    assert result["lost_pct"] == pytest.approx(-5.0)
    assert result["lost_mwh"] < 0


def test_records_outside_normal_operation_are_ignored():
    stopped = records(power_factor=0.0, timeon=589)
    assessed = pd.concat([records(), stopped])
    result = lost_production(records(), assessed)
    assert result["records_assessed"] == 48
    assert result["lost_pct"] == pytest.approx(0.0)


def test_a_record_running_exactly_590_seconds_counts_as_normal_operation():
    result = lost_production(records(), records(timeon=590))
    assert result["records_assessed"] == 48


def test_period_runs_from_its_first_day_to_the_end_of_its_last_day():
    stamps = ["2020-12-31 23:50", "2021-01-01 00:00", "2021-09-22 23:50", "2021-09-23 00:00"]
    rows = pd.DataFrame({"TimeStamp": pd.to_datetime(stamps)})
    kept = in_period(rows, ("2021-01-01", "2021-09-22"))
    assert list(kept["TimeStamp"]) == list(pd.to_datetime(stamps[1:3]))


def test_committed_lost_mwh_is_expected_minus_actual():
    with DATA.open(newline="") as f:
        for row in csv.DictReader(f):
            gap = float(row["expected_mwh"]) - float(row["actual_mwh"])
            assert float(row["lost_mwh"]) == pytest.approx(gap, abs=1e-6), row["turbine_id"]


def test_records_outside_normal_operation_do_not_shape_the_baseline():
    stopped = records(power_factor=0.0, timeon=589)
    result = lost_production(pd.concat([records(), stopped]), records())
    assert result["lost_pct"] == pytest.approx(0.0)


def test_assessed_bin_with_no_baseline_curve_is_dropped_and_counted():
    # Review Focus 3: the baseline has only 9 normal records at 10.2 m/s, so that bin has no curve.
    baseline = pd.concat(
        [records(wind_speeds=[4.2, 6.2, 8.2]), records(per_bin=9, wind_speeds=[10.2])]
    )
    result = lost_production(baseline, records(power_factor=0.9))
    assert result["records_assessed"] == 36
    assert result["records_dropped"] == 12
    assert result["bins_dropped"] == 1
    assert result["coverage_pct"] == pytest.approx(75.0)
    assert result["lost_pct"] == pytest.approx(10.0)


def test_no_usable_baseline_reports_no_figure_instead_of_zero():
    result = lost_production(records(per_bin=3), records())
    assert result["records_assessed"] == 0
    assert result["records_dropped"] == 48
    assert result["lost_pct"] is None


def test_records_with_missing_wind_speed_or_power_are_ignored():
    gaps = records(wind_speeds=[6.2], per_bin=2)
    gaps.loc[0, "wtc_AcWindSp_mean"] = float("nan")
    gaps.loc[1, "wtc_ActPower_mean"] = float("nan")
    result = lost_production(records(), pd.concat([records(), gaps]))
    assert result["records_assessed"] == 48
    assert result["records_dropped"] == 0


def test_committed_table_has_21_turbines_and_only_the_agreed_columns():
    with DATA.open(newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        assert reader.fieldnames == COLUMNS
    assert COLUMNS == [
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
    assert [r["turbine_id"] for r in rows] == [f"T{n:02d}" for n in range(1, 22)]
