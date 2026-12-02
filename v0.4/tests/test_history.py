import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import import_history as history


class HistoryTests(unittest.TestCase):
    def test_import_sorts_by_utc_day_quarantines_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            data = root / "data"
            end = datetime(2026, 3, 8, 0, 0, tzinfo=timezone.utc).timestamp()
            (source / "20260307_230000_hail_speed.csv").write_text(
                f"Time,Unit,Magnitude,Speed\n{end + 1},mps,8,12\n"
                f"{end - 1},mps,9,13\n946684850,mps,8,4\n"
                "\0\0\0\n"
            )
            (source / "20260307_230000_hail_range.csv").write_text(
                f"Time,Unit,Range\n{end - 2},m,3\n"
            )

            def fake_plot(csv_dir, plot_dir, timestamp):
                (plot_dir / f"hail_speed_{timestamp:%Y%m%dT%H%M%SZ}.png").write_bytes(b"plot")

            with mock.patch.object(history, "plot_window", side_effect=fake_plot):
                history.import_history(source, data, end + 10000)
                history.import_history(source, data, end + 10000)
            with (data / "csv/2026-03-07_hail_speed.csv").open(newline="") as stream:
                self.assertEqual(list(csv.reader(stream)), [
                    ["Time", "Unit", "Magnitude", "Speed"],
                    [str(end - 1), "mps", "9", "13"],
                ])
            self.assertTrue((data / "csv/2026-03-08_hail_speed.csv").exists())
            self.assertTrue((data / "csv/2026-03-07_hail_range.csv").exists())
            quarantined = [json.loads(row) for row in (data / "imports/legacy_quarantine.jsonl").read_text().splitlines()]
            self.assertEqual(len(quarantined), 2)
            self.assertIn("timestamp", quarantined[0]["reason"])
            self.assertEqual(quarantined[1]["row"], ["\0\0\0"])
            self.assertEqual(len(list((data / "plots").glob("*.png"))), 4)
            conflict = data / "csv/2026-03-07_hail_speed.csv"
            conflict.write_bytes(b"do not replace")
            with self.assertRaises(FileExistsError):
                history.import_history(source, data, end + 10000)
            self.assertEqual(conflict.read_bytes(), b"do not replace")

    def test_existing_plot_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            data = root / "data"
            (data / "plots").mkdir(parents=True)
            timestamp = datetime(2026, 3, 8, 0, 5, tzinfo=timezone.utc).timestamp()
            (source / "20260308_000000_hail_speed.csv").write_text(
                f"Time,Unit,Magnitude,Speed\n{timestamp},mps,8,12\n"
            )
            existing = data / "plots/hail_speed_20260308T001000Z.png"
            existing.write_bytes(b"existing")

            def fake_plot(csv_dir, plot_dir, end):
                (plot_dir / f"hail_speed_{end:%Y%m%dT%H%M%SZ}.png").write_bytes(b"generated")

            with mock.patch.object(history, "plot_window", side_effect=fake_plot):
                history.import_history(source, data, timestamp + 10000)
            self.assertEqual(existing.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
