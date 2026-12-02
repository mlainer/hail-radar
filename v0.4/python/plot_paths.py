import re
from pathlib import Path


PLOT_NAME = re.compile(r"hail_speed_\d{8}T\d{6}Z\.png")
DAY_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")


def plot_day(name):
    return f"{name[11:15]}-{name[15:17]}-{name[17:19]}"


def find_plot(directory, name):
    day = directory / plot_day(name)
    if not day.is_symlink():
        path = day / name
        if not path.is_symlink() and path.is_file():
            return path
    legacy = directory / name
    if not legacy.is_symlink() and legacy.is_file():
        return legacy
    return None


def list_plots(directory):
    names = set()
    for path in directory.iterdir():
        if path.is_symlink():
            continue
        if PLOT_NAME.fullmatch(path.name) and path.is_file():
            names.add(path.name)
        elif DAY_NAME.fullmatch(path.name) and path.is_dir():
            for child in path.iterdir():
                if (PLOT_NAME.fullmatch(child.name) and plot_day(child.name) == path.name
                        and not child.is_symlink() and child.is_file()):
                    names.add(child.name)
    return sorted(names, reverse=True)
