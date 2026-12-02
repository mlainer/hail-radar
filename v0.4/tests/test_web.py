import importlib.util
import json
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from unittest import mock
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "web"))
spec = importlib.util.spec_from_file_location("radar_web", ROOT / "web/server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


class LiveDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.end = datetime(2026, 3, 8, 0, 10, tzinfo=timezone.utc).timestamp()
        self.reader = web.LiveData(self.root)

    def test_midnight_filters_partial_rows_and_append(self):
        start = self.end - 1800
        yesterday = self.root / "2026-03-07_hail_speed.csv"
        today = self.root / "2026-03-08_hail_speed.csv"
        yesterday.write_text(f"Time,Unit,Magnitude,Speed\n{start - 1},mps,8,2\n{start},mps,8,2\n")
        today.write_text(
            f"{self.end - 10},mps,65,25\n{self.end},mps,8,12\n"
            f"{self.end - 2},mph,8,2\n{self.end - 2},mps,4,2\n"
            f"{self.end - 2},mps,8,-2\nbad,row\n{self.end - 1},mps,8,"
        )
        self.assertEqual(self.reader.window(self.end)["points"],
                         [[start, 2, 8], [self.end - 10, 25, 65]])
        with today.open("a") as stream:
            stream.write("12\n")
        self.assertEqual(self.reader.window(self.end)["points"],
                         [[start, 2, 8], [self.end - 10, 25, 65], [self.end - 1, 12, 8]])
        self.assertEqual(self.reader.window(self.end + 1)["points"],
                         [[self.end - 10, 25, 65], [self.end - 1, 12, 8], [self.end, 12, 8]])

    def test_truncation_replacement_and_backward_clock(self):
        today = self.root / "2026-03-08_hail_speed.csv"
        today.write_text(f"{self.end - 100},mps,8,12\n")
        self.assertEqual(len(self.reader.window(self.end)["points"]), 1)
        today.write_text("")
        self.assertEqual(self.reader.window(self.end)["points"], [])
        today.write_text(f"{self.end - 120},mps,9,13\n")
        self.assertEqual(self.reader.window(self.end)["points"], [[self.end - 120, 13, 9]])
        replacement = self.root / "replacement"
        replacement.write_text(f"{self.end - 200},mps,10,14\n")
        replacement.replace(today)
        self.assertEqual(self.reader.window(self.end)["points"], [[self.end - 200, 14, 10]])
        self.reader.window(self.end + 1800)
        self.assertEqual(self.reader.window(self.end)["points"], [[self.end - 200, 14, 10]])

    def test_empty_and_read_errors_reset_cache(self):
        self.assertEqual(self.reader.window(self.end)["points"], [])
        today = self.root / "2026-03-08_hail_speed.csv"
        today.write_text("x" * 65537)
        with self.assertRaises(ValueError):
            self.reader.window(self.end)
        today.write_text(f"{self.end - 1},mps,8,12\n")
        self.assertEqual(self.reader.window(self.end)["points"], [[self.end - 1, 12, 8]])
        today.unlink()
        self.root.rmdir()
        with self.assertRaises(FileNotFoundError):
            self.reader.window(self.end)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.plots = root / "plots"
        self.csvs = root / "csv"
        self.events = root / "hail_events"
        self.plots.mkdir()
        self.csvs.mkdir()
        self.events.mkdir()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(
            self.plots, self.csvs, event_dir=self.events))
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.temp.cleanup()

    def test_listing_and_download(self):
        old = "hail_speed_20260307T235000Z.png"
        latest = "hail_speed_20260308T001000Z.png"
        csv_name = "2026-03-08_hail_speed.csv"
        (self.plots / old).write_bytes(b"old")
        (self.plots / "2026-03-08").mkdir()
        (self.plots / "2026-03-08" / latest).write_bytes(b"new")
        (self.csvs / csv_name).write_bytes(b"Time,Unit\n")
        with urlopen(self.base + "/") as response:
            page = response.read().decode()
        self.assertIn(f'<img src="/plots/{latest}"', page)
        self.assertNotIn(old, page)
        self.assertIn("2026-03-07", page)
        with urlopen(self.base + "/?day=2026-03-07") as response:
            page = response.read().decode()
        self.assertIn(old, page)
        self.assertNotIn(f'href="/plots/{latest}">{latest}</a>', page)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base + "/?day=2026-02-31")
        self.assertEqual(error.exception.code, 400)
        self.assertIn(csv_name, page)
        with urlopen(self.base + "/csv/" + csv_name) as response:
            self.assertEqual(response.read(), b"Time,Unit\n")
            self.assertIn("attachment", response.headers["Content-Disposition"])
        with urlopen(Request(self.base + "/plots/" + latest, method="HEAD")) as response:
            self.assertEqual(response.headers["Content-Length"], "3")

    def test_empty_and_restricted_paths(self):
        (self.csvs / "secret.txt").write_text("private")
        (self.plots / "hail_speed_20260308T001000Z.png").symlink_to(self.csvs / "secret.txt")
        with urlopen(self.base + "/") as response:
            page = response.read().decode()
        self.assertIn("No plot available yet", page)
        for path in ("/csv/secret.txt", "/csv/%2e%2e/secret.txt",
                     "/plots/hail_speed_20260308T001000Z.png"):
            with self.assertRaises(HTTPError) as error:
                urlopen(self.base + path)
            self.assertEqual(error.exception.code, 404)

    def test_save_event_keeps_original_and_saved_copy(self):
        name = "hail_speed_20260308T001000Z.png"
        (self.plots / "2026-03-08").mkdir()
        original = self.plots / "2026-03-08" / name
        original.write_bytes(b"original")
        with urlopen(self.base + "/") as response:
            page = response.read().decode()
        token = re.search(r'name="token" value="([^"]+)"', page).group(1)

        def save(plot_name, form_token=token):
            data = urlencode({"token": form_token, "name": plot_name}).encode()
            return urlopen(Request(self.base + "/favorite", data=data))

        with save(name) as response:
            self.assertIn(name, response.read().decode())
            self.assertTrue(response.url.endswith("/hail-events"))
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual((self.events / name).read_bytes(), b"original")
        original.write_bytes(b"new")
        with save(name):
            pass
        self.assertEqual(original.read_bytes(), b"new")
        self.assertEqual((self.events / name).read_bytes(), b"original")
        with urlopen(self.base + "/events/" + name) as response:
            self.assertEqual(response.read(), b"original")
        with urlopen(self.base + "/") as response:
            self.assertIn("Saved in Hail Events", response.read().decode())
        for invalid, token_value, status in (
            (name, "wrong", 403),
            ("../" + name, token, 400),
            ("hail_speed_20260309T001000Z.png", token, 404),
        ):
            with self.assertRaises(HTTPError) as error:
                save(invalid, token_value)
            self.assertEqual(error.exception.code, status)
        linked = self.plots / "hail_speed_20260310T001000Z.png"
        linked.symlink_to(original)
        with self.assertRaises(HTTPError) as error:
            save(linked.name)
        self.assertEqual(error.exception.code, 404)
        self.assertEqual(original.read_bytes(), b"new")
        self.assertEqual((self.events / name).read_bytes(), b"original")

    def test_event_directory_failure_is_visible(self):
        name = "hail_speed_20260308T001000Z.png"
        (self.plots / name).write_bytes(b"original")
        with urlopen(self.base + "/") as response:
            token = re.search(r'name="token" value="([^"]+)"', response.read().decode()).group(1)
        self.events.rmdir()
        data = urlencode({"token": token, "name": name}).encode()
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.base + "/favorite", data=data))
        self.assertEqual(error.exception.code, 503)
        self.assertEqual((self.plots / name).read_bytes(), b"original")

    def test_settings_form_and_reset(self):
        settings = {"sample_rate": 20000, "power": "max", "speed_magnitude": 8, "range_magnitude": 8,
                    "speed_magnitude_max": 0, "range_magnitude_max": 0,
                    "min_speed": 1.0, "max_speed": 0.0, "min_range": 1.0, "max_range": 0.0, "direction": "inbound",
                    "report_delay": 100}
        with mock.patch.object(web, "radar_request",
                               side_effect=lambda path, request: {"ok": True, "settings": settings}) as radar:
            with urlopen(self.base + "/settings") as response:
                page = response.read().decode()
            self.assertIn("Minimum speed magnitude", page)
            token = re.search(r'name="token" value="([^"]+)"', page).group(1)
            data = urlencode({"token": token, "action": "reset"}).encode()
            with urlopen(Request(self.base + "/settings", data=data)) as response:
                self.assertIn("Settings confirmed", response.read().decode())
            self.assertTrue(any(call.args[1] == {"action": "reset"} for call in radar.call_args_list))
            form = dict(settings, token=token, action="apply")
            with urlopen(Request(self.base + "/settings", data=urlencode(form).encode())) as response:
                self.assertIn("Settings confirmed", response.read().decode())
            self.assertTrue(any(call.args[1] == {"action": "apply", "settings": settings}
                                for call in radar.call_args_list))
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(self.base + "/settings", data=urlencode(
                    {"token": "wrong", "action": "reset"}).encode()))
            self.assertEqual(error.exception.code, 403)

    def test_live_routes_and_failure(self):
        now = datetime(2026, 3, 8, 0, 10, tzinfo=timezone.utc).timestamp()
        (self.csvs / "2026-03-08_hail_speed.csv").write_text(f"{now - 1},mps,8,12\n")
        with urlopen(self.base + "/") as response:
            self.assertIn('href="/live"', response.read().decode())
        with urlopen(self.base + "/live") as response:
            self.assertIn('src="/live.js"', response.read().decode())
        with urlopen(self.base + "/live.js") as response:
            self.assertIn(b'fetch("/api/live"', response.read())
        with mock.patch.object(web.time, "time", return_value=now):
            with urlopen(self.base + "/api/live") as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(json.load(response)["points"], [[now - 1, 12, 8]])
            (self.csvs / "2026-03-08_hail_speed.csv").write_text("x" * 65537)
            with self.assertRaises(HTTPError) as error:
                urlopen(self.base + "/api/live")
            self.assertEqual(error.exception.code, 500)


if __name__ == "__main__":
    unittest.main()
