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
                                     b'{"time":"1772928000","unit":"m","range":"4"}\n')
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        files = list(Path(temp).glob("*_hail_*.csv"))
                        if len(files) == 2 and all(len(f.read_text().splitlines()) >= _ + 2 for f in files):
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
                lines = path.read_text().splitlines()
                self.assertEqual(len(lines), 3)
                self.assertEqual(sum(line.startswith("Time,") for line in lines), 1)


if __name__ == "__main__":
    unittest.main()
