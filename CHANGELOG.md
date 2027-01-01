# Changelog

## 0.3.1

- Filter non-finite, zero, negative and out-of-range readings during SQLite import for state of charge (up to 101%), battery health (up to 105%) and capacity (up to 250 Ah). Keep zeros for current, power and speed.
- Record rejected parameter names in trip summaries. Reprocess stored recordings on startup to remove rejected samples from earlier imports while retaining original archives.
- Test filtering, duplicate imports, backfill, signed energy and zero readings.
- Document counter resets and the limitations of energy estimates.
