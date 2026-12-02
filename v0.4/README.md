# Hail radar v0.4

This is an isolated deployment based on the top-level C++ logger and
`python/plot_hail_speed.py`. Existing deployments and data are not changed.

```
v0.4/
  main.cpp                   radar serial logger
  python/plot_hail_speed.py  rolling-window plotter and scheduler
  python/radar_filters.py    shared plot and live-view filters
  web/                       local browser and live chart
  Dockerfile                 multi-stage image for all services
  docker-compose.yml         radar, plotter and web
  data/csv/                  daily raw speed and range CSVs (UTC)
  data/plots/YYYY-MM-DD/     timestamped 30-minute PNGs by end day (UTC)
  data/hail_events/          copies of selected plots
  data/imports/              legacy import manifest and quarantined rows
```

## Field Wi-Fi and local browser

The Pi's NetworkManager profile `hail-radar-hotspot` starts the WPA2 hotspot
`Hail-Radar` at boot and uses `10.42.0.1` on `wlan0`. Connect the phone to
that network and visit **http://10.42.0.1:8080/**. Android may warn that this
network has no internet; choose to stay connected. The page shows the latest
plot and links to archived plots and raw CSV downloads. Select an available UTC
day to browse its plots; the day is the plot's end time, so a plot may include
data from the preceding day. Use **Save as hail event** to copy a plot into
`data/hail_events/` and find it later under **Hail Events**. The original is
never moved or deleted, and saved copies are shared between devices and retained
indefinitely. Include this directory in backups. Reload for archived plot
updates. **Live radar** shows a rolling 30-minute scatter chart that
refreshes every five seconds, without internet access. Colours approximate
signal magnitude; the saved PNG has the detailed plot and GPS/temperature
annotations. An empty live chart does not confirm that the radar is connected;
failed updates are marked stale. Live and archived plots use the same filters.

On the Pi, a privileged user can retrieve the hotspot password with:

```sh
sudo nmcli --show-secrets --get-values 802-11-wireless-security.psk connection show hail-radar-hotspot
```

The web page is also accessible on other Pi network interfaces at
`http://<pi-address>:8080/`. **It has no separate login and uses unencrypted
HTTP**: anyone who can reach that port can read the plots (including GPS
coordinates) and CSVs. Use it only on trusted networks; Wi-Fi WPA2 protects
the hotspot connection, not access from Ethernet or other networks. A
NetworkManager shared connection may also provide hotspot clients access to
an available upstream network.

The **Radar settings** page changes sample rate, transmit power, speed and range magnitude
thresholds, minimum and maximum speed and range, direction, and report delay. Each field
has an explanation and supported values. The logger owns the serial port and
requires the radar to confirm each change before saving it in
`data/control/settings.json`. On failure it tries to restore the previous
settings; if restoration cannot be confirmed, the logger restarts. The page
reports failures rather than claiming success.

The saved settings are reapplied by the logger after restart or power-on.
**Restore hail defaults** restores this application's original settings,
not the radar's factory defaults. The sensor's `A!` flash-save command is not
sent automatically; settings persist on the Pi, not necessarily in the
sensor's flash. Keep the `data/control` directory when backing up the
deployment. The logger and web container share it for a private Unix socket;
do not manually run multiple loggers against the same UART or control folder.

As with plots, anyone who can reach the unauthenticated web page can change
radar settings. Only use trusted networks. The plotter has separate validity
filters: it discards speed below 0.5 or above 25 m/s, magnitude below 5 or
above 65, and negative speed values. Changing radar filters does not change
those plot filters. The current controls assume a range-capable OPS243
variant; firmware that does not confirm a command will reject the change.

The Pi has one Wi-Fi interface: while the hotspot is active it cannot use
that interface for its normal Wi-Fi connection. To return to home Wi-Fi:

```sh
sudo nmcli connection modify hail-radar-hotspot connection.autoconnect no
sudo nmcli connection up 'netplan-wlan0-@home'
```

To re-enable the hotspot now and at boot:

```sh
sudo nmcli connection modify hail-radar-hotspot connection.autoconnect yes
sudo nmcli connection up hail-radar-hotspot
```

Those commands change the active Wi-Fi connection and can interrupt remote
access. Keep an Ethernet or local console connection available.

## Deployment

On the Raspberry Pi, enable the serial hardware and disable the serial login
console. Confirm `/dev/serial0` is the radar's UART and that no other process
or container is using it. If necessary, set `RADAR_DEVICE` to another host
device before running Compose; inside the container it is `/dev/serial0`.
The radar and Pi are assumed to power on together. Disabling the serial
console in `raspi-config` requires a reboot to remove the kernel console from
the UART; stopping `serial-getty` alone does not remove the kernel console.

On this Pi, Docker is rootless and `/dev/ttyAMA0` initially belongs to root
with mode `0600`, so the `pi` user cannot open it. If that still applies,
install the supplied udev rule once on the host (it grants ownership of this
UART to `pi` and group access to `dialout`):

```sh
sudo install -m 0644 99-hail-radar.rules /etc/udev/rules.d/99-hail-radar.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=tty --sysname-match=ttyAMA0
sudo udevadm settle
ls -l /dev/ttyAMA0
```

For another username or UART, review and adjust the rule before installing.
Do not grant all users access to the serial device.

The logger sets the radar's clock once at startup, and CSV timestamps come
from the radar. Configure the Pi to restore the system clock from its
battery-backed RTC in UTC before Docker starts; use NTP when available to
keep the clocks accurate. Verify this after a reboot with networking disabled:
`timedatectl` should show the correct system and RTC times before the radar
starts. Both services wait for a clock later than 2019, but this is only a
sanity check: it does not verify the RTC or NTP. An inaccurate or stale clock
produces inaccurate timestamps and plots. Do not rely on this check as proof
that the host restores the RTC at boot.

From this directory:

```sh
docker compose build
docker compose up -d
docker compose logs -f
```

Docker must be enabled at boot; for rootless Docker enable its user service
and user lingering. The services use `restart: unless-stopped` to
restart with Docker after reboot or process failure. A manually stopped service
stays stopped. Stop the old radar logger before starting this one: two readers
must not use the same serial device. Stop this deployment with
`docker compose down` (data is retained).

## Data and plots

The logger appends to `data/csv/YYYY-MM-DD_hail_speed.csv` and
`YYYY-MM-DD_hail_range.csv`, rotating by host UTC date, not by process
restart. Headers are written only for new or empty files. The plotter reads
today's and, across midnight, yesterday's speed CSV; it filters radar timestamps
to the preceding 30 minutes and preserves the existing speed/magnitude filters.
it produces a PNG immediately and then on each UTC 10-minute boundary. A plot
with zero measurements is still saved if there is no valid data. Hail gamma
fitting is skipped when there are too few distinct measurements.
Range messages containing multiple distances are saved as one CSV row per
distance, sharing the radar timestamp and unit.

Plots also show temperature as a thin, semi-transparent red dashed line on the
right-hand axis and the latest valid GPS fix (with its UTC time), within the same
30-minute window. This styling applies to newly generated plots. Missing
data is labelled unavailable; old values are never carried forward. The plotter reads the systemd loggers'
hourly files through read-only mounts from `/home/pi/temperature/data` and
`/home/pi/gps/data`, without changing either service. Their filenames and
temperature timestamps must use UTC; the Pi's current timezone is UTC. GPS
coordinates are included in the archived PNGs; protect them accordingly.

Raw CSVs are **never deleted**. After each plot run the plotter deletes plots
older than 1 hour whose 30-minute window has no valid detection (only when a CSV
exists for that window). Plots with detections and saved hail events are kept.
Monitor disk space and back up the `data` directory.
Historical CSVs are not imported automatically or modified.
If the radar's clock drifts, restart the radar service after confirming the host
clock is correct to resynchronize it.

Existing flat plots can be organized without regenerating or overwriting them:
`docker run --rm -v "$PWD/data/plots:/data/plots" hail-radar-v03 python3 /app/organize_plots.py /data/plots`.
The website can also read flat plots until they are moved.

### Importing legacy CSVs

The optional importer reads legacy `YYYYMMDD_HHMMSS_hail_*.csv` files without
changing them. It groups valid readings by their recorded UTC day, quarantines
malformed rows and implausible timestamps in `data/imports/legacy_quarantine.jsonl`,
and records source hashes and counts in `data/imports/legacy_manifest.json`.
It creates 30-minute plots at ten-minute UTC boundaries from each session's
first reading through 30 minutes after its last, including gaps. Header-only
files have no timestamps and cannot define a session. Existing plots are never
replaced; existing daily CSVs or reports that differ cause the import to stop
instead of overwriting them.

Build the image first, then from `v0.4` run:

```sh
docker run --rm \
  -v /path/to/legacy/data:/history:ro \
  -v "$PWD/data:/data" \
  -v /home/pi/temperature/data:/sources/temperature:ro \
  -v /home/pi/gps/data:/sources/gps:ro \
  hail-radar-v03 python3 /app/import_history.py /history /data
```

Replace `/path/to/legacy/data` with an absolute path. The import can be rerun
to resume missing plots if the inputs and generated CSVs remain unchanged.

The bind-mounted data directories are created by Compose and are excluded from
Git and the Docker build context. If permissions prevent writing, correct them
on the host before starting. Check logs for serial, disk, or plotting errors.
