#!/usr/bin/env python3
"""Move flat archived plots into UTC day directories without overwriting."""

import argparse
import os
from pathlib import Path

from plot_paths import PLOT_NAME, plot_day


def organize(directory):
    sources = sorted(path for path in directory.iterdir()
                     if PLOT_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file())
    for source in sources:
        day = directory / plot_day(source.name)
        if day.is_symlink() or (day.exists() and not day.is_dir()):
            raise FileExistsError(f"Invalid day directory: {day}")
        target = day / source.name
        if target.is_symlink() or (target.exists() and not os.path.samefile(source, target)):
            raise FileExistsError(f"Refusing to overwrite plot: {target}")
    for source in sources:
        day = directory / plot_day(source.name)
        day.mkdir(exist_ok=True)
        target = day / source.name
        try:
            os.link(source, target)
        except FileExistsError:
            if target.is_symlink() or not os.path.samefile(source, target):
                raise
        source.unlink()
        print(f"Moved: {source.name} -> {day.name}/", flush=True)
    return len(sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing archived plots")
    args = parser.parse_args()
    print(f"Organized {organize(args.directory)} plots.", flush=True)
