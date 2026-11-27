# Source of `turbines.csv`

Clerc, A., & Lingkan, E. (2026). Hill of Towie wind farm open dataset (Version 2.1.0). Zenodo. https://doi.org/10.5281/zenodo.22662930. Released by RES on behalf of TRIG, CC BY 4.0. Derived figures computed by Kiley Sullivan.

## Method

The table is built by `scripts/lost_production.py` from the dataset's ten-minute records, keeping only normal operation: records where the turbine ran for at least 590 of the 600 seconds. Each turbine's expected output is its own power curve from the baseline period, 2020-01-01 to 2020-12-31: mean power in 0.5 m/s wind-speed bins, using only bins with at least 10 records. Lost production is expected minus actual output, summed over the turbine's normal-operation records in the assessed period, 2021-01-01 to 2021-09-22, leaving out the few whose wind-speed bin has no baseline curve (under 0.2 percent of any turbine's records), so downtime is not counted and a turbine that beat its baseline has a negative figure. Both periods end before the first of the dataset's documented upgrade works began on 2021-09-23, so every turbine is in the same configuration throughout, and the baseline is a full year so each curve covers every season. `farm_curve_lost_pct` repeats the calculation against one curve built from all 21 turbines as a cross-check only, because it reads differences between the turbines' own wind sensors as lost production.

## Where the method does not hold

- Air density is not corrected for. The baseline covers a full year and the assessed period runs from January to September, so it has none of the dense air of October to December, when a turbine produces more at the same wind speed. Measured against the same months of 2020 instead, the farm's mean lost production moves by 0.03 percentage points (0.39 to 0.36), single turbines move by up to 0.54, and one turbine changes place in the lowest third; the highest third is unchanged.
- The spread is narrow, from -1.52 to 3.02 percent, so differences between turbines near the middle are within that noise.
- Wind speed comes from each turbine's own sensor on the nacelle. A sensor that drifts between the two periods would read as lost or gained production.

The raw dataset files are not in this repository.
