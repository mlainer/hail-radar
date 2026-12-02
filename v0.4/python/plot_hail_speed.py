"""
Plot the preceding rolling 30 minutes of hail radar data.
"""

import io
import os
from pathlib import Path
import sys
import time

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from scipy.stats import gengamma
from plot_paths import find_plot, list_plots, plot_day
from radar_filters import (
    MAG_MAX_VALID, MAG_MIN_VALID, SPEED_MAX_VALID, SPEED_MIN_VALID, SPLIT_VELOCITY,
)

# Colour scale limits
MAG_CBAR_VMIN   =  5.0
MAG_CBAR_VMAX   = 40.0

# Axis display limits (shared across all plots)
SPEED_YLIM = (0, 22)
MAG_CBAR_LIM = (MAG_CBAR_VMIN, MAG_CBAR_VMAX)

RAIN_CMAP = "cool"        # cyan → magenta – visible on white background
HAIL_CMAP = "plasma"


# ---------------------------------------------------------------------------

def load_window(data_dir: Path, end: pd.Timestamp) -> pd.DataFrame:
    start = end - pd.Timedelta(minutes=30)
    frames = []
    for day in pd.date_range(start.normalize(), end.normalize(), freq="D"):
        path = data_dir / f"{day:%Y-%m-%d}_hail_speed.csv"
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            continue
        # Ignore a row still being written by the logger.
        data = data[:data.rfind(b"\n") + 1]
        if not data:
            continue
        frames.append(pd.read_csv(io.BytesIO(data)))

    if not frames:
        return pd.DataFrame(columns=["Time", "Unit", "Magnitude", "Speed", "dt"])
    df = pd.concat(frames, ignore_index=True)
    for column in ("Time", "Speed", "Magnitude"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df = df[df["Unit"] == "mps"].copy()
    df = df.dropna(subset=["Time", "Speed", "Magnitude"])
    df = df[
        (df["Speed"]     >= SPEED_MIN_VALID) & (df["Speed"]     <= SPEED_MAX_VALID) &
        (df["Magnitude"] >= MAG_MIN_VALID)   & (df["Magnitude"] <= MAG_MAX_VALID)
    ]
    df["dt"] = pd.to_datetime(df["Time"], unit="s", utc=True, errors="coerce")
    return df[(df["dt"] >= start) & (df["dt"] < end)]


def load_auxiliary(data_dir: Path, end: pd.Timestamp, source: str) -> pd.DataFrame:
    start = end - pd.Timedelta(minutes=30)
    frames = []
    for hour in pd.date_range(start.floor("h"), end.floor("h"), freq="h"):
        if source == "temperature":
            path = data_dir / f"{hour:%Y-%m-%d_%H}.csv"
        else:
            path = data_dir / f"gps_{hour:%Y%m%d_%H}.csv"
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            continue
        data = data[:data.rfind(b"\n") + 1]
        if not data:
            continue
        try:
            if source == "temperature":
                frame = pd.read_csv(io.BytesIO(data), header=None,
                                    names=["Time", "Temperature"], dtype=str)
            else:
                frame = pd.read_csv(io.BytesIO(data), dtype=str)
            required = (["Time", "Temperature"] if source == "temperature"
                        else ["Time", "Latitude", "Longitude"])
            if not set(required).issubset(frame.columns):
                raise ValueError(f"missing columns: {', '.join(required)}")
            frames.append(frame)
        except (ValueError, pd.errors.ParserError) as exc:
            print(f"Cannot read {source} data from {path}: {exc}", file=sys.stderr, flush=True)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["dt"] = pd.to_datetime(df["Time"], utc=True, errors="coerce")
    return df[(df["dt"] >= start) & (df["dt"] < end)].copy()


def gps_summary(gps_dir: Path, end: pd.Timestamp) -> str:
    try:
        df = load_auxiliary(gps_dir, end, "gps")
    except OSError as exc:
        print(f"Cannot read gps data: {exc}", file=sys.stderr, flush=True)
        return "GPS: unavailable"
    if not df.empty:
        df["Latitude"] = pd.to_numeric(df["Latitude"], errors="coerce")
        df["Longitude"] = pd.to_numeric(df["Longitude"], errors="coerce")
        df = df[df["Latitude"].between(-90, 90) & df["Longitude"].between(-180, 180)]
        if not df.empty:
            fix = df.sort_values("dt").iloc[-1]
            return (f"GPS: {fix['Latitude']:.5f}°, {fix['Longitude']:.5f}° "
                    f"({fix['dt']:%H:%M:%S} UTC)")
    return "GPS: unavailable"


def plot_window(data_dir: Path, out_dir: Path, end: pd.Timestamp):
    chunk = load_window(data_dir, end)
    out_dir.mkdir(parents=True, exist_ok=True)
    for ws in [end - pd.Timedelta(minutes=30)]:
        we = end

        rain = chunk[chunk["Speed"] <  SPLIT_VELOCITY]
        hail = chunk[chunk["Speed"] >= SPLIT_VELOCITY]

        # Per-window axis limits derived from the observed data
        mag_vmin = max(MAG_MIN_VALID, np.floor(chunk["Magnitude"].min() / 5) * 5) if not chunk.empty else MAG_CBAR_VMIN
        mag_vmax = min(MAG_MAX_VALID, np.ceil(chunk["Magnitude"].max() / 5) * 5) if not chunk.empty else MAG_CBAR_VMAX
        if mag_vmin == mag_vmax:
            mag_vmax = mag_vmin + 5
        norm = Normalize(vmin=mag_vmin, vmax=mag_vmax)
        speed_ymax = max(12.0, np.ceil(chunk["Speed"].max() / 2) * 2 + 2) if not chunk.empty else 12.0
        speed_ylim = (0, speed_ymax)

        # --- figure layout ---------------------------------------------------
        fig = plt.figure(figsize=(14, 11))
        temp_dir = Path(os.environ.get("TEMPERATURE_DIR", "/sources/temperature"))
        gps_dir = Path(os.environ.get("GPS_DIR", "/sources/gps"))
        fig.text(0.5, 0.985, gps_summary(gps_dir, end),
                 ha="center", va="top", fontsize=10)
        # Scatter plot – top portion, full width
        ax = fig.add_axes([0.07, 0.52, 0.88, 0.40])
        temp_ax = ax.twinx()
        ax.set_zorder(temp_ax.get_zorder() + 1)
        ax.patch.set_visible(False)
        temp_ax.set_ylabel("Temperature (°C)", color="red", fontsize=12, labelpad=8)
        temp_ax.tick_params(axis="y", colors="red", labelsize=10)
        try:
            temperatures = load_auxiliary(temp_dir, end, "temperature")
        except OSError as exc:
            print(f"Cannot read temperature data: {exc}", file=sys.stderr, flush=True)
            temperatures = pd.DataFrame()
        if not temperatures.empty:
            temperatures["Temperature"] = pd.to_numeric(temperatures["Temperature"], errors="coerce")
            temperatures.loc[~np.isfinite(temperatures["Temperature"]), "Temperature"] = np.nan
            temperatures = temperatures.sort_values("dt")
        if not temperatures.empty and temperatures["Temperature"].notna().any():
            marker = "o" if temperatures["Temperature"].notna().sum() == 1 else None
            temp_ax.plot(temperatures["dt"], temperatures["Temperature"],
                         color="red", linestyle="--", linewidth=0.5, alpha=0.5, marker=marker)
        else:
            temp_ax.set_yticks([])
            ax.text(0.99, 0.98, "Temperature unavailable", transform=ax.transAxes,
                    ha="right", va="top", color="red", fontsize=9)
        # Hail size distribution histogram – bottom portion, centred, narrower
        ax_hist = fig.add_axes([0.27, 0.05, 0.38, 0.27])

        if not rain.empty:
            ax.scatter(
                rain["dt"], rain["Speed"],
                c=rain["Magnitude"], cmap=RAIN_CMAP, norm=norm,
                s=6, alpha=0.75, linewidths=0, rasterized=True,
            )
        if not hail.empty:
            ax.scatter(
                hail["dt"], hail["Speed"],
                c=hail["Magnitude"], cmap=HAIL_CMAP, norm=norm,
                s=6, alpha=0.75, linewidths=0, rasterized=True,
            )

        # --- hail size distribution histogram --------------------------------
        # Formula: v = 15 * D^0.5  →  D = (v/15)^2 * 10  [D in mm]
        if not hail.empty:
            hail_w = hail.copy()
            hail_w["D_mm"] = (hail_w["Speed"] / 15.0) ** 2 * 10
            BIN = 3   # mm – edges at 3.5, 6.5, 9.5 … → centres at 5, 8, 11 …
            d_hi = np.ceil(hail_w["D_mm"].max() / BIN) * BIN + BIN
            bins_mm = np.arange(3.5, max(d_hi, 3.5 + 2 * BIN), BIN)

            # Per-bin: count and mean radar magnitude
            bar_mids, bar_counts, bar_mmags = [], [], []
            for bl, br in zip(bins_mm[:-1], bins_mm[1:]):
                mask_b = (hail_w["D_mm"] >= bl) & (hail_w["D_mm"] < br)
                cnt = int(mask_b.sum())
                bar_mids.append((bl + br) / 2)
                bar_counts.append(cnt)
                bar_mmags.append(hail_w.loc[mask_b, "Magnitude"].mean() if cnt else np.nan)

            d_cmap = plt.get_cmap(HAIL_CMAP)
            for mid, cnt, mmag in zip(bar_mids, bar_counts, bar_mmags):
                if cnt == 0:
                    continue
                color = d_cmap(norm(mmag)) if not np.isnan(mmag) else "0.7"
                ax_hist.bar(mid, cnt, width=BIN * 0.82,
                            color=color, edgecolor="white", linewidth=0.5)
                ax_hist.text(mid, cnt * 1.25, str(cnt),
                             ha="center", va="bottom", fontsize=8, color="0.2")

            # Generalized gamma distribution fit on diameter data
            fit_peak = 0
            if len(hail_w) >= 3 and hail_w["D_mm"].nunique() >= 3:
                try:
                    a_fit, c_fit, loc_fit, scale_fit = gengamma.fit(hail_w["D_mm"], floc=0)
                    x_cont = np.linspace(bins_mm[0], bins_mm[-1] + BIN, 300)
                    pdf_scaled = (gengamma.pdf(x_cont, a_fit, c_fit, loc=loc_fit, scale=scale_fit)
                                  * len(hail) * BIN)
                    if not np.all(np.isfinite(pdf_scaled)):
                        raise ValueError("non-finite gamma fit")
                    ax_hist.plot(x_cont, pdf_scaled, color="black", linewidth=1.8,
                                 zorder=10, label="Gen. Gamma fit")
                    median_val = float(gengamma.median(a_fit, c_fit, loc=loc_fit, scale=scale_fit))
                    y_med = float(gengamma.pdf(median_val, a_fit, c_fit, loc=loc_fit, scale=scale_fit)
                                  * len(hail) * BIN)
                    ax_hist.axvline(median_val, color="black", linewidth=1.3,
                                    linestyle="--", zorder=10)
                    ax_hist.text(median_val + BIN * 0.15, y_med * 1.08,
                                 f"median = {median_val:.1f} mm",
                                 fontsize=8.5, color="black", va="bottom")
                    fit_peak = pdf_scaled.max()
                except (ValueError, RuntimeError, FloatingPointError) as exc:
                    print(f"Could not fit hail distribution: {exc}", file=sys.stderr, flush=True)

            y_top = max(max(bar_counts), fit_peak, 1) * 4
            ax_hist.set_xlim(bins_mm[0] - BIN * 0.6, bins_mm[-1] + BIN * 0.6)
            ax_hist.set_ylim(bottom=0.7, top=y_top)
            ax_hist.set_yscale("log")
            ax_hist.set_xlabel("Hail Diameter  (mm)", fontsize=11, labelpad=6)
            ax_hist.set_ylabel("Count", fontsize=11)
            # One dedicated tick per bar at bar midpoint
            ax_hist.set_xticks(bar_mids)
            ax_hist.set_xticklabels(
                [f"{m:.0f}" for m in bar_mids], fontsize=9
            )
            ax_hist.tick_params(axis="y", labelsize=9)
            ax_hist.grid(True, linestyle="--", linewidth=0.5, alpha=0.4, axis="y")
            # Formula – top-right, below the n= annotation
            ax_hist.text(
                0.97, 0.87,
                r"$D\,[\mathrm{mm}] = \left(\frac{v}{15}\right)^{\!2}\!\times\,10\,[\mathrm{Gokhale, 1975}]$",
                transform=ax_hist.transAxes,
                ha="right", va="top", fontsize=9, color="0.3",
            )
            # Number of hail measurements
            ax_hist.text(
                0.97, 0.97, f"n = {len(hail):,} hail measurements",
                transform=ax_hist.transAxes,
                ha="right", va="top", fontsize=9,
                bbox=dict(boxstyle="round,pad=0.3", facecolor="white",
                          alpha=0.85, edgecolor="0.75"),
            )
            ax_hist.set_title(f"Hail Size Distribution  (ΔD = {BIN} mm)", fontsize=11, pad=8)
        else:
            ax_hist.text(0.5, 0.5, "No hail in\nthis window",
                         ha="center", va="center", fontsize=11,
                         transform=ax_hist.transAxes, color="0.55")
            ax_hist.set_axis_off()

        # X axis ----------------------------------------------------------------
        ax.set_xlim(ws.to_pydatetime(), we.to_pydatetime())
        ax.xaxis.set_major_locator(mdates.MinuteLocator(interval=1))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax.xaxis.set_minor_locator(mdates.SecondLocator(bysecond=[30]))
        plt.setp(ax.xaxis.get_majorticklabels(), rotation=90, ha="center", fontsize=8.5)

        # Y axis ----------------------------------------------------------------
        ax.set_ylim(*speed_ylim)
        ax.set_ylabel("Terminal Velocity  (m s$^{-1}$)", fontsize=12, labelpad=8)
        fig.text(0.51, 0.46, "Time (UTC)", ha="center", va="top", fontsize=12)
        ax.tick_params(axis="y", labelsize=10)
        ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.4)

        # Rain / hail separator -------------------------------------------------
        ax.axhline(SPLIT_VELOCITY, color="0.35", linewidth=1.4, linestyle="--", zorder=5)
        ax.text(
            ws + pd.Timedelta(seconds=45), SPLIT_VELOCITY + 0.35,
            "Hail", fontsize=9, color="0.3", va="bottom",
        )
        ax.text(
            ws + pd.Timedelta(seconds=45), SPLIT_VELOCITY - 0.35,
            "Rain", fontsize=9, color="0.3", va="top",
        )

        # Title
        date_str = ws.strftime("%Y-%m-%d")
        time_str = f"{ws.strftime('%H:%M')}\u2013{we.strftime('%H:%M')} UTC"
        ax.set_title(
            f"Terminal Velocity  |  {date_str}  {time_str}  "
            f"({len(chunk)} measurements)",
            fontsize=13, pad=8,
        )

        # Two colorbars below ---------------------------------------------------
        cbar_ticks = np.arange(mag_vmin, mag_vmax + 1, 5)

        # Colorbars – between scatter x-labels and histogram
        rain_cbar_ax = fig.add_axes([0.07, 0.38, 0.38, 0.018])
        cb_rain = fig.colorbar(
            ScalarMappable(norm=norm, cmap=RAIN_CMAP),
            cax=rain_cbar_ax, orientation="horizontal",
        )
        cb_rain.set_label("Rain — Radar Magnitude  (a.u.)", fontsize=10, labelpad=5)
        cb_rain.ax.tick_params(labelsize=9)
        cb_rain.set_ticks(cbar_ticks)

        hail_cbar_ax = fig.add_axes([0.52, 0.38, 0.38, 0.018])
        cb_hail = fig.colorbar(
            ScalarMappable(norm=norm, cmap=HAIL_CMAP),
            cax=hail_cbar_ax, orientation="horizontal",
        )
        cb_hail.set_label("Hail — Radar Magnitude  (a.u.)", fontsize=10, labelpad=5)
        cb_hail.ax.tick_params(labelsize=9)
        cb_hail.set_ticks(cbar_ticks)

        # Save ------------------------------------------------------------------
        name = f"hail_speed_{we:%Y%m%dT%H%M%SZ}.png"
        day_dir = out_dir / plot_day(name)
        day_dir.mkdir(parents=True, exist_ok=True)
        out_path = day_dir / name
        temp_path = out_path.with_suffix(".tmp")
        saved = False
        try:
            existing = find_plot(out_dir, name)
            if existing is not None:
                print(f"Keeping existing plot: {existing}", flush=True)
            else:
                fig.savefig(temp_path, format="png", dpi=150, bbox_inches="tight")
                try:
                    os.link(temp_path, out_path)
                    saved = True
                except FileExistsError:
                    if out_path.is_symlink() or not out_path.is_file():
                        raise
                    print(f"Keeping existing plot: {out_path}", flush=True)
        finally:
            plt.close(fig)
            temp_path.unlink(missing_ok=True)
        if saved:
            print(f"Saved: {out_path} ({len(chunk)} points)", flush=True)


# ---------------------------------------------------------------------------

def cleanup_empty_plots(data_dir: Path, out_dir: Path, now: pd.Timestamp, dry_run: bool = False) -> int:
    """Delete plots older than 1 hour whose window has no valid detection.

    CSV files are never touched. A plot is kept when no CSV exists for its
    window, because then absence of detections cannot be proven.
    """
    removed = 0
    cutoff = now - pd.Timedelta(hours=1)
    for name in list_plots(out_dir):
        end = pd.to_datetime(name[11:26], format="%Y%m%dT%H%M%S", utc=True)
        if end > cutoff:
            continue
        start = end - pd.Timedelta(minutes=30)
        days = pd.date_range(start.normalize(), end.normalize(), freq="D")
        if not any((data_dir / f"{d:%Y-%m-%d}_hail_speed.csv").is_file() for d in days):
            continue
        try:
            if len(load_window(data_dir, end)):
                continue
        except (OSError, ValueError, KeyError, pd.errors.ParserError):
            continue
        path = find_plot(out_dir, name)
        if path is None:
            continue
        if not dry_run:
            path.unlink(missing_ok=True)
        removed += 1
        print(f"{'Would delete' if dry_run else 'Deleted'} empty plot: {path}", flush=True)
    return removed


if __name__ == "__main__":
    data_dir = Path(os.environ.get("CSV_DIR", "/data/csv"))
    out_dir = Path(os.environ.get("PLOT_DIR", "/data/plots"))
    if "--cleanup-dry-run" in sys.argv:
        print(cleanup_empty_plots(data_dir, out_dir, pd.Timestamp.now(tz="UTC"), True), "plots would be deleted")
        sys.exit(0)
    while True:
        now = pd.Timestamp.now(tz="UTC")
        if now.year < 2020:
            print("Waiting for a plausible system clock", file=sys.stderr, flush=True)
            time.sleep(5)
            continue
        try:
            plot_window(data_dir, out_dir, now.floor("10min"))
        except (OSError, ValueError, KeyError, pd.errors.ParserError) as exc:
            print(f"Plot failed: {exc}", file=sys.stderr, flush=True)
            plt.close("all")
        try:
            cleanup_empty_plots(data_dir, out_dir, now)
        except OSError as exc:
            print(f"Cleanup failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(600 - time.time() % 600 + 1)
