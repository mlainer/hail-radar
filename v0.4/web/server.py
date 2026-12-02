#!/usr/bin/env python3
import html
import hmac
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit

from live_data import LiveData

PLOT_NAME = re.compile(r"hail_speed_\d{8}T\d{6}Z\.png")
CSV_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_hail_(?:speed|range)\.csv")


def files_in(directory, pattern):
    return sorted(
        (path.name for path in directory.iterdir()
         if pattern.fullmatch(path.name) and not path.is_symlink() and path.is_file()),
        reverse=True,
    )


def radar_request(control_dir, request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(60)
        client.connect(str(control_dir / "radar.sock"))
        client.sendall(json.dumps(request).encode() + b"\n")
        with client.makefile("rb") as stream:
            response = stream.readline(16385)
    if not response.endswith(b"\n") or len(response) > 16384:
        raise ValueError("Invalid response from radar logger")
    return json.loads(response)


def save_event(plot_dir, event_dir, name):
    source = plot_dir / name
    if source.is_symlink():
        raise FileNotFoundError(name)
    with source.open("rb") as original:
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(dir=event_dir, prefix=".event-", delete=False) as copy:
                temp_name = copy.name
                shutil.copyfileobj(original, copy)
                copy.flush()
                os.fsync(copy.fileno())
            try:
                os.link(temp_name, event_dir / name)
            except FileExistsError:
                existing = event_dir / name
                if existing.is_symlink() or not existing.is_file():
                    raise
        finally:
            if temp_name is not None:
                os.unlink(temp_name)


def make_handler(plot_dir, csv_dir, control_dir=Path("/data/control"),
                 event_dir=Path("/data/hail_events")):
    csrf_token = secrets.token_urlsafe(32)
    live_data = LiveData(csv_dir)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(False)

        def do_HEAD(self):
            self.respond(True)

        def page(self, title, body, status=200, head_only=False):
            page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>body {{ font: 16px system-ui, sans-serif; margin: auto; max-width: 1000px; padding: 1rem; color: #17212b; }}
img {{ width: 100%; height: auto; }} li {{ padding: .3rem 0; overflow-wrap: anywhere; }}
a {{ color: #005aa9; }} details {{ margin: 1.2rem 0; }}
label {{ display: block; font-weight: bold; margin-top: 1.2rem; }}
input, select, button {{ font: inherit; padding: .5rem; max-width: 100%; }}
small {{ display: block; margin: .3rem 0; }} button {{ margin: .6rem .5rem .6rem 0; }}</style>
</head><body>{body}</body></html>""".encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head_only:
                self.wfile.write(page)

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in ("/settings", "/favorite"):
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > 8192:
                    raise ValueError("Invalid request size")
                if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError("Invalid request format")
                form = parse_qs(self.rfile.read(size).decode("utf-8"), strict_parsing=True)
                if any(len(values) != 1 for values in form.values()):
                    raise ValueError("Duplicate form field")
                if not hmac.compare_digest(form.get("token", [""])[0], csrf_token):
                    self.send_error(403, "Invalid form token; reload the page")
                    return
                if path == "/favorite":
                    name = form["name"][0]
                    if not PLOT_NAME.fullmatch(name):
                        self.send_error(400, "Invalid plot name")
                        return
                    source = plot_dir / name
                    if source.is_symlink() or not source.is_file():
                        self.send_error(404, "Plot not found")
                        return
                    save_event(plot_dir, event_dir, name)
                    self.send_response(303)
                    self.send_header("Location", "/hail-events")
                    self.end_headers()
                    return
                action = form.get("action", [""])[0]
                if action == "reset":
                    request = {"action": "reset"}
                elif action == "apply":
                    request = {"action": "apply", "settings": {
                        "sample_rate": int(form["sample_rate"][0]),
                        "power": form["power"][0],
                        "speed_magnitude": int(form["speed_magnitude"][0]),
                        "range_magnitude": int(form["range_magnitude"][0]),
                        "speed_magnitude_max": int(form["speed_magnitude_max"][0]),
                        "range_magnitude_max": int(form["range_magnitude_max"][0]),
                        "min_speed": float(form["min_speed"][0]),
                        "max_speed": float(form["max_speed"][0]),
                        "min_range": float(form["min_range"][0]),
                        "max_range": float(form["max_range"][0]),
                        "direction": form["direction"][0],
                        "report_delay": int(form["report_delay"][0]),
                    }}
                else:
                    raise ValueError("Unknown action")
                result = radar_request(control_dir, request)
            except (OSError, ValueError, KeyError, UnicodeError) as exc:
                if path == "/favorite":
                    self.log_error("Cannot save hail event: %s", exc)
                    self.page("Event not saved", f"<h1>Event not saved</h1><p>{html.escape(str(exc))}</p>"
                              '<p><a href="/">Back to plots</a></p>', 503)
                    return
                self.page("Settings unavailable", f"<h1>Settings unavailable</h1><p>{html.escape(str(exc))}</p>"
                          '<p><a href="/settings">Back to settings</a></p>', 503)
                return
            if not result.get("ok"):
                self.page("Settings not applied", f"<h1>Settings not applied</h1>"
                          f"<p>{html.escape(str(result.get('error', 'Unknown error')))}</p>"
                          '<p><a href="/settings">Back to settings</a></p>', 409)
                return
            self.send_response(303)
            self.send_header("Location", "/settings?saved=1")
            self.end_headers()

        def respond(self, head_only):
            path = unquote(urlsplit(self.path).path)
            if path == "/api/live":
                try:
                    body = json.dumps(live_data.window(time.time()), allow_nan=False,
                                      separators=(",", ":")).encode("utf-8")
                except (OSError, ValueError) as exc:
                    self.log_error("Cannot read live data: %s", exc)
                    self.send_error(500, "Cannot read live radar data")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                return
            if path == "/live.js":
                try:
                    body = Path(__file__).with_name("live.js").read_bytes()
                except OSError as exc:
                    self.log_error("Cannot read live chart script: %s", exc)
                    self.send_error(500, "Cannot load live chart")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                return
            if path == "/live":
                body = """<h1>Live radar</h1><p><a href="/">← Back to plots</a></p>
<p>Last 30 minutes; updates every five seconds. Times are UTC.</p>
<p id="live-status" role="status">Connecting to live data…</p>
<canvas id="live-chart" style="width:100%;height:420px;display:block"
aria-label="Live radar speed scatter plot"></canvas>
<p>Rain: cyan to magenta. Hail: purple to yellow. The black dashed line marks their 10 m/s boundary. Brighter colours indicate stronger radar magnitude.</p>
<p>The live scatter uses the archived plot’s speed and magnitude filters. No detections may mean no objects were detected; it does not confirm the radar is connected. The detailed PNG remains saved every ten minutes.</p>
<noscript>JavaScript must be enabled to show the live chart.</noscript>
<script src="/live.js" defer></script>"""
                self.page("Live radar", body, head_only=head_only)
                return
            if path == "/settings":
                try:
                    result = radar_request(control_dir, {"action": "get"})
                    if not result.get("ok"):
                        raise ValueError(result.get("error", "Radar logger unavailable"))
                    settings = result["settings"]
                except (OSError, ValueError, KeyError) as exc:
                    self.page("Settings unavailable", f"<h1>Settings unavailable</h1>"
                              f"<p>{html.escape(str(exc))}</p><p><a href='/'>Back</a></p>",
                              503, head_only)
                    return

                def choices(key, options):
                    return "".join(f'<option value="{html.escape(str(value))}"'
                                   f'{" selected" if settings[key] == value else ""}>'
                                   f'{html.escape(label)}</option>' for value, label in options)

                saved = "<p>Settings confirmed by the radar and saved.</p>" if urlsplit(self.path).query == "saved=1" else ""
                body = f"""<h1>Radar settings</h1><p><a href="/">← Back to plots</a></p>{saved}
<p>Changes apply immediately and are restored when the logger starts. Reset restores the original hail-radar settings, not factory defaults.</p>
<p>For maximum filters, zero means unlimited. Any non-zero maximum must be at least its minimum. This menu bounds values for the hail application; the radar API supports additional values.</p>
<form method="post" action="/settings"><input type="hidden" name="token" value="{csrf_token}">
<h2>Detection and power</h2>
<label for="sample_rate">Sample rate (SI / SV / S1 / S2 / SL / SC)</label><small>Radar samples per second, not plot frequency. Low rates improve speed resolution but limit maximum measurable speed: about 3.1 m/s at 1,000 or 15.5 m/s at 5,000 samples/s. High rates are coarser.</small>
<select id="sample_rate" name="sample_rate">{choices("sample_rate", [(1000, "1,000 samples/s"), (5000, "5,000 samples/s"), (10000, "10,000 samples/s"), (20000, "20,000 samples/s (default)"), (50000, "50,000 samples/s"), (100000, "100,000 samples/s")])}</select>
<label for="power">Radar transmit power (PX / P3 / P7)</label><small>Lower transmit power reduces detection range; it does not significantly reduce overall module power consumption.</small>
<select id="power" name="power">{choices("power", [("max", "Maximum / overdrive (default)"), ("mid", "Medium (−1.4 dB)"), ("min", "Minimum (−9 dB)")])}</select>
<label for="speed_magnitude">Minimum speed magnitude (M&gt;)</label><small>Reject weaker motion signals. Lower values are more sensitive but may include noise. Default: 8; 0 disables the minimum.</small>
<input id="speed_magnitude" name="speed_magnitude" type="number" min="0" max="65" step="1" value="{settings["speed_magnitude"]}" required>
<label for="speed_magnitude_max">Maximum speed magnitude (M&lt;)</label><small>Discard motion signals stronger than this value. Default: 0 (unlimited).</small>
<input id="speed_magnitude_max" name="speed_magnitude_max" type="number" min="0" max="65" step="1" value="{settings["speed_magnitude_max"]}" required>
<label for="range_magnitude">Minimum range magnitude (m&gt;)</label><small>Reject weaker range signals. Lower values are more sensitive. Default: 8; 0 disables the minimum. Requires a range-capable model.</small>
<input id="range_magnitude" name="range_magnitude" type="number" min="0" max="65" step="1" value="{settings["range_magnitude"]}" required>
<label for="range_magnitude_max">Maximum range magnitude (m&lt;)</label><small>Discard range signals stronger than this value. Default: 0 (unlimited).</small>
<input id="range_magnitude_max" name="range_magnitude_max" type="number" min="0" max="65" step="1" value="{settings["range_magnitude_max"]}" required>
<h2>Speed and range filters</h2>
<label for="min_speed">Minimum reported speed (R&gt;, m/s)</label><small>Speeds below this value are not logged. Default: 1; 0 disables the minimum. Plots separately filter speeds outside 0.5–25 m/s.</small>
<input id="min_speed" name="min_speed" type="number" min="0" max="25" step="0.001" value="{settings["min_speed"]}" required>
<label for="max_speed">Maximum reported speed (R&lt;, m/s)</label><small>Speeds above this value are filtered by the radar. Default: 0 (unlimited); the plot separately excludes speeds above 25 m/s.</small>
<input id="max_speed" name="max_speed" type="number" min="0" max="25" step="0.001" value="{settings["max_speed"]}" required>
<label for="min_range">Minimum reported range (r&gt;, m)</label><small>Ranges below this value are filtered. Default: 1; 0 disables the minimum. Range filtering can also affect speed reports.</small>
<input id="min_range" name="min_range" type="number" min="0" max="60" step="0.001" value="{settings["min_range"]}" required>
<label for="max_range">Maximum reported range (r&lt;, m)</label><small>Ranges above this value are filtered. Default: 0 (unlimited). The range filter can also affect speed reports.</small>
<input id="max_range" name="max_range" type="number" min="0" max="60" step="0.001" value="{settings["max_range"]}" required>
<label for="direction">Direction filter (R+ / R− / R|)</label><small>Choose approaching, receding, or both. Plots currently discard negative speed values, so some receding readings may not appear.</small>
<select id="direction" name="direction">{choices("direction", [("inbound", "Approaching (default)"), ("outbound", "Receding"), ("both", "Both directions")])}</select>
<h2>Reporting</h2>
<label for="report_delay">Delay between reports (W0 / WI / WV / WX / WL / WC / WD / WM)</label><small>Delay after processing each report; actual output rate also depends on processing time. Very short delays can exceed the UART's capacity. Default: 100 ms.</small>
<select id="report_delay" name="report_delay">{choices("report_delay", [(0, "0 ms"), (1, "1 ms"), (5, "5 ms"), (10, "10 ms"), (50, "50 ms"), (100, "100 ms (default)"), (500, "500 ms"), (1000, "1,000 ms")])}</select>
<p>Output format, m/s units, timestamp and UART remain fixed to keep logging compatible.</p>
<button type="submit" name="action" value="apply">Apply and save</button>
<button type="submit" name="action" value="reset" formnovalidate>Restore hail defaults</button></form>
<details><summary>Other radar commands (reference only)</summary>
<p><strong>Averaging (K+/K−, Y/y):</strong> smooths or combines measurements; different modes can alter timing and data interpretation. Not controlled here.</p>
<p><strong>Buffer and resolution (S&lt;, S&gt;, Xn):</strong> change resolution and processing rate and can interact with sampling settings. Not enabled here.</p>
<p><strong>Output format and reports (OJ, OS, OD, OM, OT, OU, On):</strong> control JSON, speed, range, magnitude, timestamps, units and number of results. Kept fixed because the CSV logger depends on them.</p>
<p><strong>Serial interface (I), raw data (OR/OF), hibernate (Z), factory reset (AX):</strong> can interrupt communication, change data format or stop measurements. These are deliberately unavailable.</p>
<p><strong>Clock (C=), persistent memory (A!), transmit frequency (T), cosine correction (^), alerts and GPIO:</strong> affect timing, calibration or hardware behaviour and are not changed by this menu.</p></details>
<p><a href="https://omnipresense.com/wp-content/uploads/2025/09/AN-010-AC_API_Interface.pdf">Full OmniPreSense API reference</a> (internet required; support varies by model and firmware)</p>"""
                self.page("Radar settings", body, head_only=head_only)
                return
            if path == "/":
                try:
                    plots = files_in(plot_dir, PLOT_NAME)
                    csvs = files_in(csv_dir, CSV_NAME)
                    events = set(files_in(event_dir, PLOT_NAME))
                except OSError as exc:
                    self.log_error("Cannot list data: %s", exc)
                    self.send_error(500, "Cannot read data")
                    return
                latest = (f'<a href="/plots/{quote(plots[0])}">'
                          f'<img src="/plots/{quote(plots[0])}" alt="Latest hail radar plot"></a>'
                          if plots else "<p>No plot available yet.</p>")

                def favorite(name):
                    if name in events:
                        return "Saved in Hail Events"
                    return (f'<form method="post" action="/favorite" style="display:inline">'
                            f'<input type="hidden" name="token" value="{csrf_token}">'
                            f'<input type="hidden" name="name" value="{html.escape(name)}">'
                            f'<button type="submit">Save as hail event</button></form>')

                def links(names, kind):
                    if not names:
                        return "<li>None available yet</li>"
                    return "".join(
                        f'<li><a href="/{kind}/{quote(name)}">{html.escape(name)}</a></li>'
                        for name in names
                    )

                days = sorted({f"{name[11:15]}-{name[15:17]}-{name[17:19]}" for name in plots}, reverse=True)
                query = parse_qs(urlsplit(self.path).query)
                requested = query.get("day", [])
                if len(requested) > 1 or (requested and requested[0] not in days):
                    self.send_error(400, "Select an available UTC day")
                    return
                day = requested[0] if requested else (days[0] if days else "")
                selected = [name for name in plots if name[11:19] == day.replace("-", "")]
                options = "".join(f'<option value="{date}"{" selected" if date == day else ""}>{date}</option>'
                                  for date in days)
                archive = ("".join(f'<li><a href="/plots/{quote(name)}">{html.escape(name)}</a> '
                                   f'{favorite(name)}</li>' for name in selected)
                           or "<li>None available yet</li>")
                selector = (f'<form method="get" action="/"><label for="day">Select UTC day</label>'
                            f'<select id="day" name="day">{options}</select>'
                            '<button type="submit">Show plots</button></form>' if days else "")
                body = f"""<h1>Hail Radar</h1><p><a href="/live">Live radar</a> | <a href="/hail-events">Hail Events ({len(events)})</a> | <a href="/settings">Radar settings</a></p>
<p>Latest 30-minute plot. Times and filenames are UTC.</p>
{latest}
{favorite(plots[0]) if plots else ""}
<h2>Archived plots</h2>{selector}<ul>{archive}</ul>
<details><summary>CSV files ({len(csvs)})</summary><ul>{links(csvs, "csv")}</ul></details>
<p>Reload the page for the latest plot.</p>"""
                self.page("Hail Radar", body, head_only=head_only)
                return

            if path == "/hail-events":
                try:
                    events = files_in(event_dir, PLOT_NAME)
                except OSError as exc:
                    self.log_error("Cannot list hail events: %s", exc)
                    self.send_error(500, "Cannot read hail events")
                    return
                items = "".join(f'<li><a href="/events/{quote(name)}">{html.escape(name)}</a></li>'
                                for name in events) or "<li>No hail events saved yet</li>"
                self.page("Hail Events", f'<h1>Hail Events</h1><p><a href="/">← Back to plots</a></p>'
                          f'<p>Saved copies, newest first. Times are UTC.</p><ul>{items}</ul>',
                          head_only=head_only)
                return

            parts = path.split("/")
            if len(parts) != 3:
                self.send_error(404)
                return
            kind, name = parts[1:]
            if kind == "plots" and PLOT_NAME.fullmatch(name):
                directory = plot_dir
            elif kind == "events" and PLOT_NAME.fullmatch(name):
                directory = event_dir
            elif kind == "csv" and CSV_NAME.fullmatch(name):
                directory = csv_dir
            else:
                self.send_error(404)
                return
            file_path = directory / name
            try:
                if file_path.is_symlink():
                    self.send_error(404)
                    return
                stream = file_path.open("rb")
            except FileNotFoundError:
                self.send_error(404)
                return
            except OSError as exc:
                self.log_error("Cannot read %s: %s", file_path, exc)
                self.send_error(500, "Cannot read data")
                return
            try:
                with stream:
                    size = os.fstat(stream.fileno()).st_size
                    self.send_response(200)
                    self.send_header("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    if kind == "csv":
                        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                    self.end_headers()
                    if not head_only:
                        remaining = size
                        while remaining:
                            chunk = stream.read(min(65536, remaining))
                            if not chunk:
                                self.close_connection = True
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
            except OSError as exc:
                self.log_error("Cannot read %s: %s", file_path, exc)
                self.close_connection = True

    return Handler


if __name__ == "__main__":
    plots = Path(os.environ.get("PLOT_DIR", "/data/plots"))
    csvs = Path(os.environ.get("CSV_DIR", "/data/csv"))
    control = Path(os.environ.get("CONTROL_DIR", "/data/control"))
    events = Path(os.environ.get("EVENT_DIR", "/data/hail_events"))
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(plots, csvs, control, events))
    print(f"Hail Radar web server listening on port {port}", flush=True)
    server.serve_forever()
