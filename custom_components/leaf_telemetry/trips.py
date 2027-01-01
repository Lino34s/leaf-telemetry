"""Import raw files into SQLite and summarise each recording. No Home Assistant imports."""
import csv
import gzip
import io
import json
import math
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median

POWER = "Potência da bateria de alta tensão do veículo elétrico"
APP_ENERGY = "Energia utilizada"
PACK = "Battery voltage"
OBD = "Voltagem do modulo OBD"
CELL = re.compile(r"^Cell #(\d+)$")
TEMP = re.compile(r"^Battery temperature #\d+$")
# Readings that cannot be physically right are reported, never used.
LIMITS = {"State of charge": (0, 101), "Battery health": (0, 105), "Battery capacity": (0, 250)}
GAP = 10.0
SUMMARY_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS pids(id INTEGER PRIMARY KEY, name TEXT UNIQUE, unit TEXT);
CREATE TABLE IF NOT EXISTS samples(ts INTEGER, pid INTEGER, value REAL, trip TEXT,
  PRIMARY KEY(ts, pid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS samples_trip ON samples(trip, pid, ts);
CREATE TABLE IF NOT EXISTS trips(start TEXT PRIMARY KEY, summary TEXT);
CREATE TABLE IF NOT EXISTS files(name TEXT PRIMARY KEY, version INTEGER);
"""
EPOCH = datetime(1970, 1, 1)


def _connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    return con


def _rows(path: Path, start: datetime):
    """Yield (local time in microseconds, name, value, unit), handling midnight."""
    midnight = (start.replace(hour=0, minute=0, second=0) - EPOCH).total_seconds()
    start_second = start.hour * 3600 + start.minute * 60 + start.second
    previous, offset = start_second, 0
    with gzip.open(path, "rb") as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig"), delimiter=";")
        next(reader, None)
        for row in reader:
            try:
                seconds, name, value, unit = float(row[0]), row[1], float(row[2]), row[3]
            except (ValueError, IndexError):
                continue
            if previous - seconds > 43200:
                offset += 86400
            previous = seconds
            yield round((midnight + offset + seconds) * 1e6), name, value, unit


def _valid_sample(name: str, value: float) -> bool:
    if name not in LIMITS:
        return True
    lower, upper = LIMITS[name]
    return math.isfinite(value) and lower < value <= upper


def import_file(path: Path, db: Path) -> dict:
    """Import one stored file (idempotent) and return its trip summary."""
    start = datetime.strptime(path.name[:19], "%Y-%m-%d_%H-%M-%S")
    trip = start.isoformat()
    with closing(_connect(db)) as con, con:
        ids = dict(con.execute("SELECT name, id FROM pids"))
        batch = []
        invalid = set()
        for ts, name, value, unit in _rows(path, start):
            if not _valid_sample(name, value):
                invalid.add(name)
                continue
            if name not in ids:
                ids[name] = con.execute(
                    "INSERT INTO pids(name, unit) VALUES(?, ?)", (name, unit)).lastrowid
            batch.append((ts, ids[name], value, trip))
        # On backfill, purge rejected samples written by 0.3.0 for this recording.
        # The original compressed CSV is retained.
        for name in invalid:
            if name in ids:
                lower, upper = LIMITS[name]
                con.execute(
                    "DELETE FROM samples WHERE trip = ? AND pid = ? "
                    "AND (value IS NULL OR value <= ? OR value > ?)",
                    (trip, ids[name], lower, upper))
        before = con.total_changes
        con.executemany("INSERT OR IGNORE INTO samples VALUES(?, ?, ?, ?)", batch)
        added = con.total_changes - before
        summary = summarise(con, trip)
        previous = con.execute("SELECT summary FROM trips WHERE start = ?", (trip,)).fetchone()
        if previous:
            invalid.update(json.loads(previous[0]).get("invalid", []))
        summary["invalid"] = sorted(invalid)
        summary["new_rows"] = added
        con.execute("INSERT OR REPLACE INTO trips VALUES(?, ?)", (trip, json.dumps(summary)))
        con.execute("INSERT OR REPLACE INTO files VALUES(?, ?)", (path.name, SUMMARY_VERSION))
    return summary


def import_pending(raw_dir: Path, db: Path) -> None:
    """Import stored files not yet processed by this summary version."""
    with closing(_connect(db)) as con:
        done = {n for (n,) in con.execute(
            "SELECT name FROM files WHERE version = ?", (SUMMARY_VERSION,))}
    for path in sorted(raw_dir.glob("*.csv.gz")):
        if path.name not in done:
            import_file(path, db)


def latest(db: Path) -> dict | None:
    with closing(_connect(db)) as con:
        row = con.execute("SELECT summary FROM trips ORDER BY start DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None


def _iso(ts: int) -> str:
    return (EPOCH + timedelta(microseconds=ts)).isoformat(timespec="seconds")


def summarise(con: sqlite3.Connection, trip: str) -> dict:
    series: dict[str, list] = {}
    for name, ts, value in con.execute(
            "SELECT p.name, s.ts, s.value FROM samples s JOIN pids p ON p.id = s.pid "
            "WHERE s.trip = ? ORDER BY s.ts", (trip,)):
        series.setdefault(name, []).append((ts, value))
    if not series:
        return {"recording_start": trip, "rows": 0, "invalid": []}
    first = min(v[0][0] for v in series.values())
    last = max(v[-1][0] for v in series.values())
    duration = (last - first) / 1e6

    # A gap is a period longer than GAP seconds with no sample of any kind.
    times = sorted({ts for values in series.values() for ts, _ in values})
    gaps = [(b - a) / 1e6 for a, b in zip(times, times[1:]) if (b - a) / 1e6 > GAP]
    out = {
        "recording_start": trip,
        "start": _iso(first), "end": _iso(last),
        "duration_min": round(duration / 60, 1),
        "rows": sum(map(len, series.values())),
        "gaps": len(gaps), "gap_min": round(sum(gaps) / 60, 1),
        "coverage_pct": round(100 * (1 - sum(gaps) / duration)) if duration else 0,
    }

    power = series.get(POWER, [])
    if len(power) > 1:
        used = regen = estimate = 0.0
        for (t0, p0), (t1, p1) in zip(power, power[1:]):
            dt = (t1 - t0) / 1e6
            kwh = (p0 + p1) / 2 * dt / 3600
            estimate -= kwh
            if dt <= GAP:
                if kwh < 0:
                    used -= kwh
                else:
                    regen += kwh
        out.update(
            energy_measured_out_kwh=round(used, 2),
            energy_measured_regen_kwh=round(regen, 2),
            energy_interpolated_net_kwh=round(estimate, 1),
            max_discharge_kw=round(max(0, -min(v for _, v in power)), 1),
            max_regen_kw=round(max(0, max(v for _, v in power)), 1))
    if APP_ENERGY in series:
        out["energy_app_kwh"] = round(max(abs(v) for _, v in series[APP_ENERGY]), 1)
    if PACK in series:
        out["pack_v_start"], out["pack_v_end"] = series[PACK][0][1], series[PACK][-1][1]
    temps = [v for n, s in series.items() if TEMP.match(n) for _, v in s]
    if temps:
        out["temp_min_c"], out["temp_max_c"] = min(temps), max(temps)
    if OBD in series:
        out["obd_v_min"] = min(v for _, v in series[OBD])
    out["invalid"] = []
    out.update(_cells(series))
    return out


def _cells(series: dict) -> dict:
    samples = sorted(
        (ts, int(m.group(1)), v) for n, s in series.items() if (m := CELL.match(n)) for ts, v in s)
    sweeps, current = [], {}
    for _, cell, value in samples:
        if cell in current:
            sweeps.append(current)
            current = {}
        current[cell] = value
    sweeps.append(current)
    full = [s for s in sweeps if len(s) == 96]
    if not full:
        return {"cell_sweeps": 0}
    deltas = [max(s.values()) - min(s.values()) for s in full]
    deviation = {c: 0.0 for c in full[0]}
    lowest = {c: 0 for c in full[0]}
    for sweep in full:
        middle = median(sweep.values())
        for cell, value in sweep.items():
            deviation[cell] += value - middle
        lowest[min(sweep, key=sweep.get)] += 1
    weakest = sorted(deviation, key=deviation.get)[:5]
    return {
        "cell_sweeps": len(full),
        "delta_min_mv": round(min(deltas)), "delta_median_mv": round(median(deltas)),
        "delta_max_mv": round(max(deltas)), "delta_mean_mv": round(mean(deltas), 1),
        "weakest_cells": [
            {"cell": c, "mean_dev_mv": round(deviation[c] / len(full), 1),
             "times_lowest": lowest[c]} for c in weakest],
        "cells_mv": [round(full[-1][c]) for c in range(1, 97)],
    }
