#!/usr/bin/env python3
import html
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlsplit


PLOT_NAME = re.compile(r"hail_speed_\d{8}T\d{6}Z\.png")
CSV_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_hail_(?:speed|range)\.csv")


def files_in(directory, pattern):
    return sorted(
        (path.name for path in directory.iterdir()
         if pattern.fullmatch(path.name) and not path.is_symlink() and path.is_file()),
        reverse=True,
    )


def make_handler(plot_dir, csv_dir):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(False)

        def do_HEAD(self):
            self.respond(True)

        def respond(self, head_only):
            path = unquote(urlsplit(self.path).path)
            if path == "/":
                try:
                    plots = files_in(plot_dir, PLOT_NAME)
                    csvs = files_in(csv_dir, CSV_NAME)
                except OSError as exc:
                    self.log_error("Cannot list data: %s", exc)
                    self.send_error(500, "Cannot read data")
                    return
                latest = (f'<a href="/plots/{quote(plots[0])}">'
                          f'<img src="/plots/{quote(plots[0])}" alt="Latest hail radar plot"></a>'
                          if plots else "<p>No plot available yet.</p>")

                def links(names, kind):
                    if not names:
                        return "<li>None available yet</li>"
                    return "".join(
                        f'<li><a href="/{kind}/{quote(name)}">{html.escape(name)}</a></li>'
                        for name in names
                    )

                body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hail Radar</title>
<style>
body {{ font: 16px system-ui, sans-serif; margin: auto; max-width: 1000px; padding: 1rem; color: #17212b; }}
img {{ width: 100%; height: auto; }} li {{ padding: .3rem 0; overflow-wrap: anywhere; }}
a {{ color: #005aa9; }} details {{ margin: 1.2rem 0; }}
</style></head><body>
<h1>Hail Radar</h1><p>Latest 30-minute plot. Times and filenames are UTC.</p>
{latest}
<details><summary>Archived plots ({len(plots)})</summary><ul>{links(plots, "plots")}</ul></details>
<details><summary>CSV files ({len(csvs)})</summary><ul>{links(csvs, "csv")}</ul></details>
<p>Reload the page for the latest plot.</p></body></html>""".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                return

            parts = path.split("/")
            if len(parts) != 3:
                self.send_error(404)
                return
            kind, name = parts[1:]
            if kind == "plots" and PLOT_NAME.fullmatch(name):
                directory = plot_dir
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
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(plots, csvs))
    print(f"Hail Radar web server listening on port {port}", flush=True)
    server.serve_forever()
