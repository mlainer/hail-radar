# hail-radar 🌩️📡

A hail speed tracking and logging system for use during hailstorms, built around the [OmniPreSense](https://omnipresense.com) OPS24x (OPS243/OPS7243) Doppler radar sensor, typically connected to a Raspberry Pi.

This repository keeps every development stage side by side in its own directory. Each version is self-contained; there is no shared code between them.

## Contents

- [Version overview](#version-overview)
- [Version details](#version-details)
- [Differences in detail](#differences-in-detail)
- [Which version should I use?](#which-version-should-i-use)
- [Known issues](#known-issues)
- [Acknowledgments](#acknowledgments)

## Version overview

| | [v0.1](v0.1/) | [v0.2](v0.2/) | [v0.3](v0.3/) | [v0.4](v0.4/) |
|---|---|---|---|---|
| **Approach** | Python speed tracker + MQTT recorder | Multi-container stack with database and web UIs | Single lightweight C++ program | Radar logger, plotter and local web UI |
| **Language** | Python 3.7 | C++, Python (Flask) | C++ | C++, Python, JavaScript |
| **Sensor access** | `pyserial`, `/dev/ttyAMA0` (or a port passed as argument) | termios, `/dev/serial0` (mapped from `/dev/ttyAMA0`) | termios, `/dev/serial0` | termios, `/dev/serial0` (configurable host device) |
| **Data format** | Plain-text reports parsed in Python; MQTT messages recorded as-is | JSON (`OJ`) from the sensor | JSON (`OJ`) from the sensor | JSON (`OJ`) from the sensor |
| **Storage** | SQLite (`MQTT_log.db`) via MQTT | MariaDB (or CSV with the alternate logger) | CSV files | Daily UTC CSVs and PNG plots grouped by day |
| **Transport** | MQTT (remote broker) | Direct to database | None, local files only | Local files and offline HTTP |
| **Deployment** | Docker Compose (2 services) | Docker Compose (5 services) | `make` or a single Dockerfile | Docker Compose (radar, plotter, web) |
| **Web UI** | None | Live max-speed display, temperature chart | None | Live scatter, day-based archives, hail events, CSV downloads and radar settings |
| **Extra sensors** | None | DS18B20 temperature (1-Wire) | None | Reads host temperature and GPS CSVs |
| **Range data** | Enabled | Only in CSV logger | Logged to a separate CSV | Logged to daily range CSV |
| **Network helper** | `wifi-to-eth-route.sh` | None | None | Optional host-managed Wi-Fi hotspot |

## Version details

### v0.1: Radar processor and MQTT logger

The first iteration, based on the OmniPreSense Python sample code.

- **`processor/ops_hail_radar.py`** configures the sensor over a serial port and runs a state machine with two states, *not tracking* and *tracking*. It filters by speed and magnitude, applies hysteresis, and calls event handlers when a target is acquired, accelerates, decelerates or is lost.
- **`processor/radar_actions.py`** contains the event handlers. They only print timestamps and are meant to be extended.
- **`mqtt_logger/start_mqtt_logger.py`** subscribes to a configured MQTT broker and topic and stores messages in the SQLite database `mqtt_logger/MQTT_log.db`. It records for one hour and then stops; the Compose restart policy starts it again. The radar processor does not itself publish to MQTT.
- **`docker-compose.yml`** starts both services (`ops_hail_radar` with `/dev/ttyACM0` mapped in, and `mqtt_logger`, which depends on it).
- **`wifi-to-eth-route.sh`** shares the Raspberry Pi's WiFi connection with an Ethernet device using `iptables` and `dnsmasq`. Review it before use: it flushes firewall rules and removes existing `dnsmasq.d` configuration files.

Typical sensor settings: units m/s (`UM`), 10 ksps sampling, maximum transmit power, report limits 0.1 to 200 m/s.

### v0.2: Container stack with database and web dashboards

**Deprecated and untested:** v0.2 is retained for reference and has known issues.

Moves from message-based recording to a stack of services that write straight to a database and show the data in the browser.

| Service | Purpose |
|---|---|
| `ops_logger` | C++ program (`hail_log_db.cpp`) reading the radar over serial and inserting each hit into MariaDB. It buffers failed inserts and reconnects when the connection is lost. |
| `db` | MariaDB (`linuxserver/mariadb:alpine`). Compose mounts `init.sql` (grants); the separate `init_db.sql` is not mounted. |
| `temp_logger` | Reads a DS18B20 1-Wire temperature sensor every 10 seconds and logs °C and °F to `temperature_db`, with exponential-backoff retries. |
| `web_temp` | Flask app (port 5000) plotting temperature history with Plotly. |
| `web_speed` | Flask-SocketIO app (port 5005) showing the maximum speed of the last 3 seconds, pushed to the browser every second. |

`ops_logger/hail_log_csv.cpp` (and its prebuilt ARM binary `hail_log_csv`) is an alternate logger that writes CSV files instead of using the database. `temp_logger.py.bac` is a backup of an earlier temperature logger without retry logic.

### v0.3: Standalone CSV logger

A minimal standalone C++ program (`main.cpp`) with no database, broker or web server.

- Opens `/dev/serial0` at 19200 baud (8N1), configures the sensor, and parses the JSON reports.
- Writes **speed** (`Time,Unit,Magnitude,Speed`) and **range** (`Time,Unit,Range`) to two CSV files in `./data/`, named with a start timestamp, e.g. `20250508_201344_hail_speed.csv` and `20250508_201344_hail_range.csv`. Starts within the same second can overwrite earlier files.
- Builds with the supplied `Makefile` (`g++ -std=c++11`) or the `Dockerfile` (Debian bullseye-slim). A prebuilt ARM binary, `start_hail_radar`, is included.
- Saves the sensor configuration to its memory (`A!`).

Build and run:

```bash
cd v0.3
mkdir -p data
make -B
./start_hail_radar
```

Requires `g++`, `make` and `nlohmann-json3-dev`.

### v0.4: Offline field deployment

- The radar logger appends speed and range readings to daily UTC CSVs across
  restarts. A separate plotter saves rolling 30-minute plots every 10 minutes.
- The plots show a temperature line and the latest valid GPS fix when available.
  The web UI provides a five-second live view, day-based plot browsing, saved
  hail-event copies, CSV downloads, and radar settings. It works without internet.
- Docker Compose runs the radar, plotter and web services. Temperature and GPS
  loggers and the optional hotspot are host services, not Compose services.
- The web UI has no login and uses HTTP; use it only on trusted networks.
  Data is retained indefinitely, so monitor disk space and back it up.

See the [v0.4 deployment guide](v0.4/README.md) for setup and operation.

## Differences in detail

### Architecture

v0.1 has a serial radar processor and a separate MQTT recorder; the processor does not publish to the recorder. v0.2 provides acquisition, storage, sensors and presentation as separate containers around a database. v0.3 uses one process for acquisition and CSV storage. v0.4 separates acquisition, plotting and web access into three containers, with optional host sensor loggers.

### Sensor configuration

All versions configure the sensor on start-up. The thresholds differ and show how the setup was tuned.

| Setting | v0.1 | v0.2 (`hail_log_db`) | v0.2 (`hail_log_csv`) | v0.3 |
|---|---|---|---|---|
| Units | `UM` (m/s) | `UM` | `UM` | `UM` |
| Magnitude filter | `M>5` | `M>8`, `m>8` (merged with `F3` by a missing comma) | `M>4`, `m>4` | `M>8`, `m>8` |
| Speed filter | `R>0.1`, `R<200` | `R>1`, `R<200` | `R>0`, `r>0` | `R>1`, `r>1` |
| Direction | bidirectional (inbound-only option commented out) | `R+` (inbound) | both directions (`R\|`) | `R+` (inbound) |
| Range report | `OD` | `Od` (disabled) | `OD` | `OD` |
| Reports per frame | `O5` (commented out) | `O1` | `O1` | `O1` |
| Persist config | no | `A!` | no (`?R` query instead) | `A!` |
| Clock sync | no (`C=` not sent) | `C=<epoch>` | `C=<epoch>` | `C=<epoch>` |

v0.1 does not request JSON output (`OJ` is commented out). Since v0.2 the host sets the sensor clock (`C=<epoch>`) so that each report carries a timestamp (`OT`), and the sensor emits JSON (`OJ`).
v0.4 uses the original v0.3 hail defaults and allows supported settings to be
changed in the web UI. Settings are persisted on the Pi and reapplied at
startup; it does not automatically send `A!` to save them in sensor flash.

### Data handling

- **v0.1**: speed events are evaluated in Python with a tracking state machine; recorded data is raw MQTT traffic in SQLite.
- **v0.2**: every JSON report with time, unit, magnitude and speed becomes a database row; the web UI aggregates on read.
- **v0.3**: reports with the required fields are written to CSV; speed and range reports are split into two timestamped files.
- **v0.4**: speed and range CSVs rotate daily in UTC; 30-minute plots are saved every 10 minutes and the live view refreshes every five seconds.

### Robustness

- **v0.1**: Docker `restart: always`; no recovery logic in code.
- **v0.2**: Docker `restart: always`; additionally the database logger reconnects and re-inserts buffered rows, and the temperature logger retries with exponential backoff.
- **v0.3**: exits on serial-read or initial file-creation errors; subsequent CSV write failures are logged.
- **v0.4**: Compose restarts services unless manually stopped; read and write errors are logged. Correct host time and a working RTC remain important for offline timestamps.

### Dependencies

| | v0.1 | v0.2 | v0.3 | v0.4 |
|---|---|---|---|---|
| Base image | `python:3.7.6-slim` | `debian:bullseye-slim` | `debian:bullseye-slim` | `debian:bookworm-slim` |
| Libraries | `pyserial`, `paho-mqtt`, `mqtt_logger` | `libmariadb`, `nlohmann-json`, `mysql-connector-python`, `flask`, Socket.IO, Plotly | `nlohmann-json` | `nlohmann-json`, Matplotlib, NumPy, pandas, SciPy |
| Infrastructure | Remote MQTT broker | MariaDB | None | Optional host GPS, temperature and hotspot services |

## Which version should I use?

- **Offline field capture, live view and archived plots** → [v0.4](v0.4/).
- **Minimal standalone CSV logger** → [v0.3](v0.3/).
- **Live display, database storage and temperature logging** → [v0.2](v0.2/) contains an example stack, but is deprecated and untested (see the known issues below).
- **Event-based tracking logic or MQTT integration** → [v0.1](v0.1/).

New development happens in newer version directories; older ones are kept for reference.

## Known issues

These are observations from reviewing the code. They are not fixed here, to keep every version as it was released.

- **v0.1**: `mqtt_logger/start_mqtt_logger.py` contains MQTT broker credentials in plain text. Treat them as compromised, rotate them, and load them from environment variables or a secrets file excluded from Git. The Compose device mapping does not match the processor's default `/dev/ttyAMA0`; configure the device and command to match your hardware. The repository also contains compiled Python caches (`__pycache__`) and a database file (`MQTT_log.db`).
- **v0.2**:
  - `web_speed/app.py` queries a `hail_speed_data` table (`time`, `speed` columns) in `hail_speed_db` on `localhost`, while `init_db.sql` creates `hail_speed` with different columns and `ops_logger` inserts into `hail_speed_data`. The table is not created anywhere, the host should be `db`, and `init_db.sql` is not mounted in `docker-compose.yml`.
  - The `web_speed` Dockerfile does not install `flask-socketio`.
  - `hail_log_db.cpp` has a missing comma after the `m>8` command, which merges it with `F3`, and uses `Od` where `OD` is likely intended. SQL statements are built by string concatenation.
  - Database credentials are hard-coded in `docker-compose.yml`, `init.sql` and the Flask apps, and the database grants `ALL PRIVILEGES` to the application user.
  - The alternate CSV logger writes to `./data/`, which is not created automatically.
- **v0.3**:
  - The program expects a `./data/` directory; create it before running, or the program exits with a "Failed to create CSV file" error. The Dockerfile does not create it either.
  - Compiled binary `start_hail_radar` is committed, as is the equivalent `hail_log_csv` in v0.2. Use `make -B` to force a local rebuild.
  - If reading from the serial port fails, the program exits instead of retrying.

## Acknowledgments

OmniPreSense for the radar hardware and sample code.
