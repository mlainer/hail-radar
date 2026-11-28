import importlib.util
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

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("radar_web", ROOT / "web/server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.plots = root / "plots"
        self.csvs = root / "csv"
        self.plots.mkdir()
        self.csvs.mkdir()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(self.plots, self.csvs))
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
        (self.plots / latest).write_bytes(b"new")
        (self.csvs / csv_name).write_bytes(b"Time,Unit\n")
        with urlopen(self.base + "/") as response:
            page = response.read().decode()
        self.assertIn(f'<img src="/plots/{latest}"', page)
        self.assertIn(old, page)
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


if __name__ == "__main__":
    unittest.main()
