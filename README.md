# Leaf Telemetry
Receives Car Scanner CSV exports in Home Assistant.
Stage 1: authenticated-by-secret webhook, validation, deduplication, original files preserved.

## Energy estimates

The importer uses the CSV time in seconds and integrates battery power by the
trapezoidal rule. Negative power denotes discharge and positive power denotes
regeneration. Net energy is discharge minus regeneration in kWh. The measured
totals exclude intervals longer than 10 seconds. The estimated net total includes
those intervals by interpolating between endpoints. A long gap can hide changes
in load or regeneration. Coverage measures gaps across all recorded parameters,
so it can overstate the coverage of power samples.

The app energy field is the maximum absolute value of the exported counter.
A reset can discard earlier consumption from this figure. For example, a jump
from −2.2 to 0 kWh in 1.23 seconds at about +8 kW corresponds to only 0.003 kWh
of regeneration. Inspect the time series for discontinuities before comparing
totals. The importer does not automatically correct resets. Neither value
establishes the actual energy consumed during missing intervals.

## Upgrading from 0.3.0

Back up the integration directory, the SQLite database using SQLite's backup API,
and the stored archives. Replace the component code and restart Home Assistant.
Keep the existing configuration and the leaf_telemetry data directory. Startup
reprocesses stored files once for the new summary version. Check the trip and
sample counts after backfill. The primary key prevents duplicate timestamp and
parameter pairs. A trip without a complete 96-cell sweep has unknown cell minimum
and maximum imbalance.

Run the standalone tests with `python3 -B -m unittest discover -s tests -v`.
