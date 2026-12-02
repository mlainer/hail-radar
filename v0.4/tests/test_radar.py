import csv
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import socket
import subprocess
import tempfile
import time
import threading
import unittest
from unittest import mock
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
spec = importlib.util.spec_from_file_location("plot_hail_speed", ROOT / "python/plot_hail_speed.py")
plot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plot)


class PlotTests(unittest.TestCase):
    def test_cleanup_deletes_only_old_empty_plots(self):
        now = pd.Timestamp("2026-03-08T12:00:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            csv, plots = root / "csv", root / "plots"
            csv.mkdir()
            (plots / "2026-03-08").mkdir(parents=True)
            row = int(pd.Timestamp("2026-03-08T09:05:00Z").timestamp())
            data = csv / "2026-03-08_hail_speed.csv"
            data.write_text(f"Time,Unit,Magnitude,Speed\n{row},mps,20,12\n")
            names = {k: f"hail_speed_20260308T{k}Z.png" for k in ("091000", "101000", "114000")}
            for n in names.values():
                (plots / "2026-03-08" / n).write_bytes(b"x")
            cleanup = plot.cleanup_empty_plots
            self.assertEqual(cleanup(csv, plots, now), 1)
            self.assertTrue((plots / "2026-03-08" / names["091000"]).exists())
            self.assertFalse((plots / "2026-03-08" / names["101000"]).exists())
            self.assertTrue((plots / "2026-03-08" / names["114000"]).exists())
            self.assertTrue(data.exists())
            data.unlink()
            self.assertEqual(cleanup(csv, plots, now), 0)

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
            summary = plot.gps_summary(gps, end)
            self.assertIn("-11.50000°, 21.50000° (00:05:00 UTC)", summary)
            missing = plot.gps_summary(root / "absent", end)
            self.assertEqual(missing, "GPS: unavailable")

    def test_auxiliary_no_valid_readings(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "2026-03-08_00.csv").write_text("2026-03-08T00:01:00,NaN\n")
            (root / "gps_20260308_00.csv").write_text(
                "Time,Latitude,Longitude,Altitude\n,,,\n2026-03-08T00:01:00Z,NaN,NaN,NaN\n"
            )
            self.assertEqual(plot.gps_summary(root, end), "GPS: unavailable")

    def test_temperature_line_on_secondary_axis(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "2026-03-07_23.csv").write_text(
                "2026-03-07T23:39:59,90\n2026-03-07T23:45:00,2\n"
                "2026-03-07T23:50:00,NaN\n"
            )
            (root / "2026-03-08_00.csv").write_text(
                "2026-03-08T00:05:00,4\n2026-03-08T00:10:00,90\n"
                "2026-03-08T00:09:59,999"
            )
            with mock.patch.dict(os.environ, {"TEMPERATURE_DIR": str(root), "GPS_DIR": str(root)}), \
                 mock.patch.object(plot.plt.Figure, "savefig", autospec=True) as save, \
                 mock.patch.object(plot.os, "link"):
                plot.plot_window(root, root / "plots", end)
            fig = save.call_args.args[0]
            speed_ax, temp_ax = fig.axes[:2]
            self.assertGreater(speed_ax.get_zorder(), temp_ax.get_zorder())
            self.assertFalse(speed_ax.patch.get_visible())
            self.assertEqual(temp_ax.get_ylabel(), "Temperature (°C)")
            line = temp_ax.lines[0]
            self.assertEqual(line.get_color(), "red")
            self.assertEqual(line.get_linestyle(), "--")
            self.assertEqual(line.get_linewidth(), 0.5)
            self.assertEqual(line.get_alpha(), 0.5)
            self.assertEqual(list(line.get_ydata()[[0, 2]]), [2, 4])
            self.assertTrue(pd.isna(line.get_ydata()[1]))
            self.assertEqual(len(line.get_xdata()), 3)
            self.assertEqual(fig.texts[0].get_text(), "GPS: unavailable")

    def test_missing_and_single_temperature_reading(self):
        end = pd.Timestamp("2026-03-08T00:10:00Z")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.dict(os.environ, {"TEMPERATURE_DIR": str(root), "GPS_DIR": str(root)}), \
                 mock.patch.object(plot.plt.Figure, "savefig", autospec=True) as save, \
                 mock.patch.object(plot.os, "link"):
                plot.plot_window(root, root / "plots", end)
                fig = save.call_args.args[0]
                self.assertEqual(len(fig.axes[1].lines), 0)
                self.assertTrue(any(t.get_text() == "Temperature unavailable" for t in fig.axes[0].texts))
                (root / "2026-03-08_00.csv").write_text("2026-03-08T00:05:00,4\n")
                plot.plot_window(root, root / "plots", end)
                fig = save.call_args.args[0]
                self.assertEqual(fig.axes[1].lines[0].get_marker(), "o")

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
            output = root / "plots/2026-03-08/hail_speed_20260308T001000Z.png"
            self.assertTrue(output.is_file())
            initial = output.read_bytes()
            (root / "2026-03-08_hail_speed.csv").write_text(
                f"Time,Unit,Magnitude,Speed\n{(end - pd.Timedelta(minutes=1)).timestamp()},mps,8,10\n"
            )
            plot.plot_window(root, root / "plots", end)
            self.assertEqual(output.read_bytes(), initial)


class LoggerTests(unittest.TestCase):
    @staticmethod
    def control(path, request):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(30)
            client.connect(str(path))
            client.sendall(json.dumps(request).encode() + b"\n")
            with client.makefile("rb") as stream:
                return json.loads(stream.readline())

    def start_logger(self, root):
        master, slave = pty.openpty()
        env = dict(os.environ, SERIAL_PORT=os.ttyname(slave), CSV_DIR=str(root), CONTROL_DIR=str(root))
        proc = subprocess.Popen([os.environ.get("RADAR_BINARY", "/usr/local/bin/hail-radar")],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        stop = threading.Event()
        drop = set()

        def emulate():
            buf = b""
            while not stop.is_set():
                if not select.select([master], [], [], 0.1)[0]:
                    continue
                try:
                    buf += os.read(master, 4096)
                except OSError:
                    return
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    command = raw.decode(errors="replace").strip()
                    if command in drop:
                        drop.remove(command)
                        continue
                    reply = None
                    if command in {"SI", "SV", "S1", "S2", "SL", "SC"}:
                        reply = {"DopplerSampleRateHz": {"SI": 1000, "SV": 5000, "S1": 10000,
                                                        "S2": 20000, "SL": 50000, "SC": 100000}[command]}
                    elif command in {"PX", "P3", "P7"}:
                        reply = {"Power": "Max"} if command == "PX" else {"PowerReduction": int(command[1:])}
                    elif command.startswith("M>"):
                        reply = {"SpeedMagnitudeMin": int(command[2:])}
                    elif command.startswith("M<"):
                        value = int(command[2:])
                        reply = {"SpeedMagnitudeMax": value if value else "No Maximum Speed Magnitude"}
                    elif command.startswith("m>"):
                        reply = {"RangeMagnitudeMin": int(command[2:])}
                    elif command.startswith("m<"):
                        value = int(command[2:])
                        reply = {"RangeMagnitudeMax": value if value else "No Maximum Range Magnitude"}
                    elif command in {"W0", "WI", "WV", "WX", "WL", "WC", "WD", "WM"}:
                        reply = {"WaitTime": {"W0": 0, "WI": 1, "WV": 5, "WX": 10, "WL": 50,
                                              "WC": 100, "WD": 500, "WM": 1000}[command]}
                    elif command.startswith("R>"):
                        reply = {"RequiredMinSpeed": float(command[2:])}
                    elif command.startswith("R<"):
                        value = float(command[2:])
                        reply = {"RequiredMaxSpeed": value if value else "No Maximum Speed"}
                    elif command.startswith("r>"):
                        reply = {"RequiredMinRange": float(command[2:])}
                    elif command.startswith("r<"):
                        value = float(command[2:])
                        reply = {"RequiredMaxRange": value if value else "No Maximum Range"}
                    elif command in {"R+", "R-", "R|"}:
                        reply = {"RequiredDirection": {"R+": "Towards Only", "R-": "Away Only", "R|": "Either"}[command]}
                    if reply:
                        os.write(master, json.dumps(reply).encode() + b"\n")

        thread = threading.Thread(target=emulate)
        thread.start()

        def cleanup():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)
            stop.set()
            thread.join(timeout=5)
            proc.stderr.close()
            os.close(master)
            os.close(slave)
            (root / "radar.sock").unlink(missing_ok=True)

        self.addCleanup(cleanup)
        path = root / "radar.sock"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not path.exists():
            if proc.poll() is not None:
                self.fail(f"logger exited: {proc.stderr.read().decode()}")
            time.sleep(0.05)
        self.assertTrue(path.exists(), "logger did not start control socket")
        return proc, master, path, drop

    def test_restarts_append_with_single_header(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for iteration in range(2):
                proc, master, path, drop = self.start_logger(root)
                try:
                    os.write(master, b'{"time":"1772928000","unit":"mps","magnitude":"8","speed":"12"}\n'
                                     b'{"time":"1772928000","unit":"m","range":"4"}\n'
                                     b'{"time":"1772928000","unit":"m","range":["2.394","6.476",10.548]}\n')
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        speed = list(root.glob("*_hail_speed.csv"))
                        ranges = list(root.glob("*_hail_range.csv"))
                        if (speed and ranges and len(speed[0].read_text().splitlines()) >= iteration + 2
                                and len(ranges[0].read_text().splitlines()) >= 1 + 4 * (iteration + 1)):
                            break
                        time.sleep(0.05)
                    else:
                        self.fail("logger did not persist both messages")
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
                    self.doCleanups()
            for path in Path(temp).glob("*.csv"):
                with path.open(newline="") as stream:
                    rows = list(csv.reader(stream))
                self.assertEqual(sum(row[0] == "Time" for row in rows), 1)
                self.assertTrue(all(len(row) == len(rows[0]) for row in rows))
                if path.name.endswith("_hail_range.csv"):
                    self.assertEqual([row[2] for row in rows[1:]], ["4", "2.394", "6.476", "10.548"] * 2)
                else:
                    self.assertEqual(len(rows), 3)

    def test_settings_apply_restart_reset_and_failed_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            proc, _, path, drop = self.start_logger(root)
            initial = self.control(path, {"action": "get"})
            updated = dict(initial["settings"], min_speed=2.0, min_range=2.0, speed_magnitude=10,
                           max_speed=15.0, max_range=40.0, speed_magnitude_max=30, range_magnitude_max=35,
                           direction="both", power="mid", sample_rate=50000, report_delay=50)
            self.assertTrue(self.control(path, {"action": "apply", "settings": updated})["ok"])
            self.assertEqual(json.loads((root / "settings.json").read_text()), updated)
            invalid = dict(updated, min_speed=1000)
            self.assertFalse(self.control(path, {"action": "apply", "settings": invalid})["ok"])
            invalid = dict(updated, min_speed=16)
            self.assertFalse(self.control(path, {"action": "apply", "settings": invalid})["ok"])
            drop.add("M>11")
            failed = self.control(path, {"action": "apply", "settings": dict(updated, speed_magnitude=11)})
            self.assertFalse(failed["ok"])
            self.assertEqual(self.control(path, {"action": "get"})["settings"], updated)
            proc.terminate()
            proc.wait(timeout=5)
            self.doCleanups()
            _, _, path, _ = self.start_logger(root)
            self.assertEqual(self.control(path, {"action": "get"})["settings"], updated)
            self.assertTrue(self.control(path, {"action": "reset"})["ok"])
            self.assertEqual(self.control(path, {"action": "get"})["settings"], initial["defaults"])
            self.doCleanups()

    def test_existing_settings_are_migrated(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            legacy = {"sample_rate": 20000, "speed_magnitude": 8, "range_magnitude": 8,
                      "min_speed": 2.0, "min_range": 1.0, "direction": "inbound", "report_delay": 100}
            (root / "settings.json").write_text(json.dumps(legacy))
            _, _, path, _ = self.start_logger(root)
            settings = self.control(path, {"action": "get"})["settings"]
            self.assertEqual(settings["min_speed"], 2.0)
            self.assertEqual(settings["power"], "max")
            self.assertEqual(settings["max_speed"], 0)
            self.assertEqual(settings["speed_magnitude_max"], 0)
            self.assertEqual(json.loads((root / "settings.json").read_text()), settings)
            self.doCleanups()

if __name__ == "__main__":
    unittest.main()
