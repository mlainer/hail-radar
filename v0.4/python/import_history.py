#!/usr/bin/env python3
"""Import legacy radar CSVs and create historical rolling plots."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile

import pandas as pd

from plot_hail_speed import plot_window
from plot_paths import find_plot, plot_day


NAME = re.compile(r"(\d{8}_\d{6})_hail_(speed|range)\.csv")
HEADERS = {"speed": ["Time", "Unit", "Magnitude", "Speed"],
           "range": ["Time", "Unit", "Range"]}
EARLIEST = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()


def collect(source, now):
    grouped = {}
    sessions = {}
    rejected = []
    files = sorted(path for path in source.iterdir() if NAME.fullmatch(path.name))
    if not files:
        raise ValueError(f"No legacy radar CSV files found in {source}")
    for path in files:
        session, kind = NAME.fullmatch(path.name).groups()
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != HEADERS[kind]:
                raise ValueError(f"Unexpected CSV header in {path}")
            for row in reader:
                reason = None
                timestamp = None
                try:
                    if len(row) != len(HEADERS[kind]):
                        raise ValueError("wrong number of columns")
                    timestamp = float(row[0])
                    numbers = [float(value) for value in row[2:]]
                    if not math.isfinite(timestamp) or not all(math.isfinite(value) for value in numbers):
                        raise ValueError("non-finite number")
                    if not row[1]:
                        raise ValueError("missing unit")
                    if timestamp < EARLIEST or timestamp > now:
                        raise ValueError("timestamp outside plausible range")
                except ValueError as exc:
                    reason = str(exc)
                if reason:
                    rejected.append({"file": path.name, "line": reader.line_num,
                                     "reason": reason, "row": row})
                    continue
                day = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")
                grouped.setdefault((day, kind), []).append((timestamp, row))
                sessions.setdefault(session, []).append(timestamp)
    return grouped, sessions, rejected


def csv_bytes(kind, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(HEADERS[kind])
    writer.writerows(row for _, row in sorted(rows, key=lambda item: item[0]))
    return output.getvalue().encode("utf-8")


def create_if_absent(path, content):
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
            raise FileExistsError(f"Refusing to overwrite different file: {path}")
        return False
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".import-", delete=False) as stream:
            temp_name = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp_name, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
                raise FileExistsError(f"Refusing to overwrite different file: {path}")
            return False
        return True
    finally:
        if temp_name is not None:
            os.unlink(temp_name)


def window_ends(sessions):
    ends = set()
    for times in sessions.values():
        first = math.floor(min(times) / 600) * 600 + 600
        last = math.floor((max(times) + 1800) / 600) * 600
        ends.update(range(first, last + 1, 600))
    return sorted(ends)


def import_history(source, data, now):
    grouped, sessions, rejected = collect(source, now)
    csv_dir = data / "csv"
    plot_dir = data / "plots"
    report_dir = data / "imports"
    for directory in (csv_dir, plot_dir, report_dir):
        directory.mkdir(parents=True, exist_ok=True)

    outputs = [(csv_dir / f"{day}_hail_{kind}.csv", csv_bytes(kind, rows))
               for (day, kind), rows in sorted(grouped.items())]
    quarantine = "".join(json.dumps(item, ensure_ascii=True) + "\n" for item in rejected).encode("utf-8")
    outputs.append((report_dir / "legacy_quarantine.jsonl", quarantine))
    ends = window_ends(sessions)
    sources = sorted(path for path in source.iterdir() if NAME.fullmatch(path.name))
    manifest = {
        "sources": [{"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                    for path in sources],
        "rows_by_output": {f"{day}_hail_{kind}.csv": len(rows)
                           for (day, kind), rows in sorted(grouped.items())},
        "quarantined_rows": len(rejected),
        "session_count": len(sessions),
        "plot_windows": len(ends),
        "window_policy": "10-minute boundaries from first report through 30 minutes after last report",
    }
    outputs.append((report_dir / "legacy_manifest.json",
                    (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")))
    for path, content in outputs:
        if path.exists() and (path.is_symlink() or not path.is_file() or path.read_bytes() != content):
            raise FileExistsError(f"Refusing to overwrite different file: {path}")
    for path, content in outputs:
        status = "Created" if create_if_absent(path, content) else "Already present"
        print(f"{status}: {path}", flush=True)

    print(f"Sessions: {len(sessions)}; quarantined rows: {len(rejected)}; plot windows: {len(ends)}",
          flush=True)
    with tempfile.TemporaryDirectory(prefix=".history-plots-", dir=plot_dir) as temporary:
        stage = Path(temporary)
        for index, timestamp in enumerate(ends, 1):
            end = pd.Timestamp(timestamp, unit="s", tz="UTC")
            name = f"hail_speed_{end:%Y%m%dT%H%M%SZ}.png"
            target_dir = plot_dir / plot_day(name)
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise FileExistsError(f"Invalid existing plot: {target}")
            if find_plot(plot_dir, name) is not None:
                print(f"[{index}/{len(ends)}] Kept existing plot: {name}", flush=True)
                continue
            plot_window(csv_dir, stage, end)
            staged = stage / plot_day(name) / name
            try:
                os.link(staged, target)
            except FileExistsError:
                if target.is_symlink() or not target.is_file():
                    raise
                print(f"Kept existing plot: {name}", flush=True)
            staged.unlink()
            print(f"[{index}/{len(ends)}] Archived: {name}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory containing legacy timestamped CSVs")
    parser.add_argument("data", type=Path, help="v0.4 data directory")
    args = parser.parse_args()
    import_history(args.source, args.data, datetime.now(timezone.utc).timestamp())
