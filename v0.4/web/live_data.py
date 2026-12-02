import csv
from datetime import datetime, timezone
import logging
import math
import os
import stat
import threading

from radar_filters import MAG_MAX_VALID, MAG_MIN_VALID, SPEED_MAX_VALID, SPEED_MIN_VALID, SPLIT_VELOCITY


class LiveData:
    def __init__(self, directory):
        self.directory = directory
        self.states = {}
        self.lock = threading.Lock()
        self.last_end = None

    def window(self, end):
        start = end - 1800
        first = datetime.fromtimestamp(start, timezone.utc).date()
        last = datetime.fromtimestamp(end, timezone.utc).date()
        names = {f"{day:%Y-%m-%d}_hail_speed.csv" for day in (first, last)}
        with self.lock:
            try:
                if not stat.S_ISDIR(self.directory.stat().st_mode):
                    raise NotADirectoryError(str(self.directory))
                if self.last_end is not None and end < self.last_end:
                    self.states.clear()
                self.last_end = end
                for name in set(self.states) - names:
                    del self.states[name]
                for name in names:
                    self._read(name, start)
                points = []
                for state in self.states.values():
                    state["points"] = [point for point in state["points"] if point[0] >= start]
                    points.extend(point for point in state["points"] if point[0] < end)
            except (OSError, ValueError):
                self.states.clear()
                self.last_end = None
                raise
        return {"start": start, "end": end, "points": sorted(points),
                "split_velocity": SPLIT_VELOCITY}

    def _read(self, name, start):
        try:
            stream = (self.directory / name).open("rb")
        except FileNotFoundError:
            self.states.pop(name, None)
            return
        with stream:
            stat = stream.seek(0, 2)
            info = os.fstat(stream.fileno())
            identity = (info.st_dev, info.st_ino)
            state = self.states.get(name)
            changed = not state or state["identity"] != identity or stat < state["offset"]
            if not changed and state["offset"]:
                stream.seek(max(0, state["offset"] - 64))
                changed = stream.read(min(64, state["offset"])) != state["tail"]
            if changed:
                state = {"identity": identity, "offset": 0, "pending": b"", "points": [], "tail": b""}
                self.states[name] = state
            stream.seek(state["offset"])
            malformed = 0
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                lines = (state["pending"] + chunk).split(b"\n")
                state["pending"] = lines.pop()
                if len(state["pending"]) > 65536:
                    raise ValueError(f"Unterminated CSV row exceeds 64 KiB in {name}")
                for line in lines:
                    try:
                        row = next(csv.reader([line.decode("utf-8")]))
                        if not row or row[0] == "Time":
                            continue
                        if len(row) != 4:
                            raise ValueError("wrong number of columns")
                        timestamp = float(row[0])
                        if row[1] != "mps" or not math.isfinite(timestamp) or timestamp < start:
                            continue
                        magnitude, speed = float(row[2]), float(row[3])
                        if (math.isfinite(magnitude) and math.isfinite(speed) and
                                MAG_MIN_VALID <= magnitude <= MAG_MAX_VALID and
                                SPEED_MIN_VALID <= speed <= SPEED_MAX_VALID):
                            state["points"].append([timestamp, speed, magnitude])
                    except (ValueError, UnicodeError, csv.Error):
                        malformed += 1
                state["offset"] = stream.tell()
            stream.seek(max(0, state["offset"] - 64))
            state["tail"] = stream.read(min(64, state["offset"]))
            if malformed:
                logging.warning("Skipped %d malformed rows in %s", malformed, name)
