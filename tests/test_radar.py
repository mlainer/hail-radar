import csv
import importlib.util
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import time
import unittest

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("plot_hail_speed", ROOT / "python/plot_hail_speed.py")
plot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plot)


class PlotTests(unittest.TestCase):
    def test_auxiliary_window_and_missing_fixes(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            temperatures = root / "temp"
            gps = root / "gps"
            temperatures.mkdir()
            gps.mkdir()
            (temperatures / "2026-03-07_23.csv").write_text(
                "2026-03-07T23:39:59,100\n2026-03-07T23:40:00,2\n"
            )
            (temperatures / "2026-03-08_00.csv").write_text(
                "2026-03-08T00:05:00,4\n2026-03-08T00:10:00,100\n"
                "2026-03-08T00:09:59,999"
            )
            (gps / "gps_20260307_23.csv").write_text(
                "Time,Latitude,Longitude,Altitude\n"
                "2026-03-07T23:39:59Z,12,30,1\n"
                "2026-03-07T23:50:00Z,10,20,1\n"
            )
            (gps / "gps_20260308_00.csv").write_text(
                "Time,Latitude,Longitude,Altitude\n"
                "2026-03-08T00:05:00Z,-11.5,21.5,1\n"
                "2026-03-08T00:06:00Z,NaN,NaN,NaN\n"
                "2026-03-08T00:07:00Z,91,5,1\n"
                "2026-03-08T00:10:00Z,1,1,1\n"
            )
            summary = plot.auxiliary_summary(temperatures, gps, end)
            self.assertIn("3.0 °C", summary)
            self.assertIn("-11.50000°, 21.50000° (00:05:00 UTC)", summary)
            missing = plot.auxiliary_summary(root / "absent", root / "absent", end)
            self.assertEqual(missing, "Temperature: unavailable  |  GPS: unavailable")

    def test_auxiliary_no_valid_readings(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "2026-03-08_00.csv").write_text("2026-03-08T00:01:00,NaN\n")
            (root / "gps_20260308_00.csv").write_text(
                "Time,Latitude,Longitude,Altitude\n,,,\n2026-03-08T00:01:00Z,NaN,NaN,NaN\n"
            )
            self.assertEqual(plot.auxiliary_summary(root, root, end),
                             "Temperature: unavailable  |  GPS: unavailable")

    def test_midnight_and_rolling_window(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            for name, rows in {
                "2026-03-07_hail_speed.csv": [
                    ("2026-03-07T23:39:59Z", "mps", 8, 12),
                    ("2026-03-07T23:40:00Z", "mps", 8, 12),
                ],
                "2026-03-08_hail_speed.csv": [
                    ("2026-03-08T00:09:59Z", "mps", 8, 13),
                    ("2026-03-08T00:10:00Z", "mps", 8, 14),
                    ("2026-03-08T00:00:00Z", "mph", 8, 12),
                ],
            }.items():
                with (data / name).open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["Time", "Unit", "Magnitude", "Speed"])
                    for timestamp, unit, magnitude, speed in rows:
                        writer.writerow([pd.Timestamp(timestamp).timestamp(), unit, magnitude, speed])
            with (data / "2026-03-08_hail_speed.csv").open("a") as stream:
                stream.write("1772928599,mps,8,")
            self.assertEqual(list(plot.load_window(data, end)["Speed"]), [12, 13])

    def test_empty_and_single_hail_plots(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plot.plot_window(root, root / "plots", end)
            self.assertTrue((root / "plots/hail_speed_20260308T001000Z.png").is_file())
            (root / "2026-03-08_hail_speed.csv").write_text(
                f"Time,Unit,Magnitude,Speed\n{(end - pd.Timedelta(minutes=1)).timestamp()},mps,8,10\n"
            )
            plot.plot_window(root, root / "plots", end)
            self.assertGreater((root / "plots/hail_speed_20260308T001000Z.png").stat().st_size, 0)


class LoggerTests(unittest.TestCase):
    def test_restarts_append_with_single_header(self):
        binary = os.environ.get("RADAR_BINARY", "/usr/local/bin/hail-radar")
        with tempfile.TemporaryDirectory() as temp:
            for _ in range(2):
                master, slave = pty.openpty()
                env = dict(os.environ, SERIAL_PORT=os.ttyname(slave), CSV_DIR=temp)
                proc = subprocess.Popen([binary], env=env, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE)
                try:
                    received = b""
                    deadline = time.monotonic() + 10
                    while b"A!\n" not in received and time.monotonic() < deadline:
                        if select.select([master], [], [], 0.2)[0]:
                            received += os.read(master, 4096)
                    self.assertIn(b"A!\n", received)
                    time.sleep(0.3)
                    os.write(master, b'{"time":"1772928000","unit":"mps","magnitude":"8","speed":"12"}\n'
                                     b'{"time":"1772928000","unit":"m","range":"4"}\n'
                                     b'{"time":"1772928000","unit":"m","range":["2.394","6.476",10.548]}\n')
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        speed = list(Path(temp).glob("*_hail_speed.csv"))
                        ranges = list(Path(temp).glob("*_hail_range.csv"))
                        if (speed and ranges and len(speed[0].read_text().splitlines()) >= _ + 2
                                and len(ranges[0].read_text().splitlines()) >= 1 + 4 * (_ + 1)):
                            break
                        time.sleep(0.05)
                    else:
                        self.fail("logger did not persist both messages")
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
                    proc.stderr.close()
                    os.close(master)
                    os.close(slave)
            for path in Path(temp).glob("*.csv"):
                with path.open(newline="") as stream:
                    rows = list(csv.reader(stream))
                self.assertEqual(sum(row[0] == "Time" for row in rows), 1)
                self.assertTrue(all(len(row) == len(rows[0]) for row in rows))
                if path.name.endswith("_hail_range.csv"):
                    self.assertEqual([row[2] for row in rows[1:]], ["4", "2.394", "6.476", "10.548"] * 2)
                else:
                    self.assertEqual(len(rows), 3)


if __name__ == "__main__":
    unittest.main()
