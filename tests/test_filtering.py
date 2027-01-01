"""Exercise the standalone importer without Home Assistant or vehicle data."""
import gzip
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

# Load only the standalone importer, without starting Home Assistant.
module_path = Path(__file__).resolve().parents[1] / "custom_components/leaf_telemetry/trips.py"
spec = importlib.util.spec_from_file_location("trips", module_path)
trips = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trips)


class FilteringTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "leaf.db"
        self.path = self.db.with_name("2026-12-28_13-48-26.csv.gz")

    def write_csv(self, rows):
        data = "SECONDS;PID;VALUE;UNITS\n" + "".join(
            f"{50000 + i};{name};{value};unit\n"
            for i, (name, value) in enumerate(rows))
        self.path.write_bytes(gzip.compress(data.encode()))

    def test_filter_and_duplicate(self):
        rows = [(name, value) for name, (_, upper) in trips.LIMITS.items()
                for value in (0, -1, upper + 1, "nan", "inf", upper)]
        rows += [(trips.POWER, -3), (trips.POWER, -3), ("Battery current", 0)]
        self.write_csv(rows)
        original = self.path.read_bytes()
        first = trips.import_file(self.path, self.db)
        second = trips.import_file(self.path, self.db)
        self.assertEqual(first["new_rows"], 6)
        self.assertEqual(second["new_rows"], 0)
        self.assertEqual(first["invalid"], sorted(trips.LIMITS))
        self.assertEqual(second["invalid"], first["invalid"])
        self.assertEqual(first["energy_measured_out_kwh"], 0.0)
        self.assertEqual(self.path.read_bytes(), original)
        with closing(sqlite3.connect(self.db)) as db:
            samples = db.execute("SELECT name,value FROM samples JOIN pids ON pid=id").fetchall()
        for name, (_, upper) in trips.LIMITS.items():
            self.assertEqual([v for n, v in samples if n == name], [upper])
        self.assertIn(("Battery current", 0), samples)

    def test_zero_and_signed_power(self):
        zeros = ["Battery current", "Velocidade (GPS)", "Velocidade média (GPS)"]
        rows = [(name, 0) for name in zeros]
        rows.extend((trips.POWER, value) for value in (-36, 0, 36, 0))
        self.write_csv(rows)
        result = trips.import_file(self.path, self.db)
        self.assertEqual(result["rows"], len(rows))
        self.assertEqual(result["energy_measured_out_kwh"], 0.01)
        self.assertEqual(result["energy_measured_regen_kwh"], 0.01)
        self.assertEqual(result["energy_interpolated_net_kwh"], 0)
        with closing(sqlite3.connect(self.db)) as db:
            stored = db.execute(
                "SELECT name,value FROM samples JOIN pids ON pid=id ORDER BY ts").fetchall()
        self.assertEqual(stored, rows)

    def test_all_invalid(self):
        self.write_csv([("State of charge", 373.556)])
        result = trips.import_file(self.path, self.db)
        self.assertEqual(result["rows"], 0)
        self.assertEqual(result["invalid"], ["State of charge"])

    def test_backfill(self):
        self.write_csv([("Battery capacity", 1671), ("Battery capacity", 153.003)])
        with closing(trips._connect(self.db)) as db, db:
            db.execute("INSERT INTO files VALUES (?,1)", (self.path.name,))
            db.execute("INSERT INTO pids VALUES (1,'Battery capacity','Ah')")
            db.execute("INSERT INTO samples VALUES (1,1,1671,'2026-12-28T13:48:26')")
        trips.import_pending(self.path.parent, self.db)
        self.assertEqual(trips.latest(self.db)["rows"], 1)
        self.assertEqual(trips.latest(self.db)["invalid"], ["Battery capacity"])
