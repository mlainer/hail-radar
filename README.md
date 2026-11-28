# Hail radar v0.3

This is an isolated deployment based on the top-level C++ logger and
`python/plot_hail_speed.py`. Existing deployments and data are not changed.

```
v0.3/
  main.cpp                   radar serial logger
  python/plot_hail_speed.py  rolling-window plotter and scheduler
  Dockerfile                 multi-stage image for both services
  docker-compose.yml         radar and independent plotter
  data/csv/                  daily raw speed and range CSVs (UTC)
  data/plots/                timestamped 30-minute PNGs (UTC)
```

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
It produces a PNG immediately and then on each UTC 10-minute boundary. A plot
with zero measurements is still saved if there is no valid data. Hail gamma
fitting is skipped when there are too few distinct measurements.
Range messages containing multiple distances are saved as one CSV row per
distance, sharing the radar timestamp and unit.

Plots also show the mean temperature and latest valid GPS fix (with its UTC
time) within the same 30-minute window. Missing data is labelled unavailable;
old values are never carried forward. The plotter reads the systemd loggers'
hourly files through read-only mounts from `/home/pi/temperature/data` and
`/home/pi/gps/data`, without changing either service. Their filenames and
temperature timestamps must use UTC; the Pi's current timezone is UTC. GPS
coordinates are included in the archived PNGs; protect them accordingly.

Raw CSVs and timestamped plots are **never automatically deleted**. Monitor
disk space and back up the `data` directory; both will grow indefinitely.
Historical CSVs in the old `../data` directory are not imported or modified.
If the radar's clock drifts, restart the radar service after confirming the host
clock is correct to resynchronize it.

The bind-mounted data directories are created by Compose and are excluded from
Git and the Docker build context. If permissions prevent writing, correct them
on the host before starting. Check logs for serial, disk, or plotting errors.
