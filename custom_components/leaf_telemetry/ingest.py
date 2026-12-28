"""Validation and storage of Car Scanner CSV files. No Home Assistant imports."""
import csv
import gzip
import hashlib
import io
import os
import re
import zlib
from datetime import datetime
from pathlib import Path

from .const import MAX_BYTES

HEADER = ["SECONDS", "PID", "VALUE", "UNITS"]
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})[ _T](\d{2})[-_:.]?(\d{2})[-_:.]?(\d{2})")


class InvalidFile(ValueError):
    """The upload is not an acceptable Car Scanner export."""


def recording_start(name: str) -> datetime:
    match = STAMP.search(name or "")
    if not match:
        raise InvalidFile("file name must contain the recording date and time")
    try:
        return datetime.strptime(" ".join(match.groups()), "%Y-%m-%d %H %M %S")
    except ValueError as err:
        raise InvalidFile("invalid date in file name") from err


def _decompress(data: bytes) -> bytes:
    if data[:2] != b"\x1f\x8b":
        return data
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
            out = handle.read(MAX_BYTES + 1)
    except (OSError, EOFError, zlib.error) as err:
        raise InvalidFile("corrupt gzip data") from err
    if len(out) > MAX_BYTES:
        raise InvalidFile("file too large")
    return out


def inspect(data: bytes) -> dict:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        raise InvalidFile("not a UTF-8 text file") from err
    reader = csv.reader(io.StringIO(text), delimiter=";")
    if next(reader, [])[:4] != HEADER:
        raise InvalidFile("unexpected CSV header")
    rows = bad = 0
    pids, first, last = set(), None, None
    for row in reader:
        try:
            seconds = float(row[0])
            float(row[2])
            pid = row[1]
        except (ValueError, IndexError):
            bad += 1
            continue
        rows += 1
        pids.add(pid)
        first = seconds if first is None else first
        last = seconds
    if not rows:
        raise InvalidFile("no readable rows")
    return {"rows": rows, "bad_rows": bad, "parameters": len(pids),
            "first_second": first, "last_second": last}


def store(data: bytes, name: str, raw_dir: Path) -> dict:
    if len(data) > MAX_BYTES:
        raise InvalidFile("file too large")
    data = _decompress(data)
    start = recording_start(name)
    info = inspect(data)
    digest = hashlib.sha256(data).hexdigest()
    raw_dir.mkdir(parents=True, exist_ok=True)
    existing = next(raw_dir.glob(f"*_{digest}.csv.gz"), None)
    target = existing or raw_dir / f"{start:%Y-%m-%d_%H-%M-%S}_{digest}.csv.gz"
    if not existing:
        temp = target.with_suffix(".tmp")
        temp.write_bytes(gzip.compress(data))
        os.replace(temp, target)
    return {**info, "status": "duplicate" if existing else "stored",
            "recording_start": start.isoformat(), "bytes": len(data), "sha256": digest}
