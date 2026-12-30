# DX Viewer — Web Client & System Controller for DX Cluster

[Leggi questo documento in Italiano](README.it.md)

**DX Viewer (v1.6)** is an integrated Linux platform for real-time monitoring, archiving, and interactive use of DX spots from a DXSpider cluster node. It combines a modular Python backend, a MariaDB relational database, an Nginx reverse proxy, a responsive Bootstrap 5 Single Page Application, and a Telegram Bot for remote Sysop administration.

---

## Key Features

- **Real-Time Spot Stream**: Continuously ingests spots from a remote DXSpider Telnet node and serves the latest 50 spots with instant client-side filtering by amateur radio band (160m through 3cm) and transmission mode (CW, SSB, FM, FT8, FT4, RTTY, PSK, WSPR, JS8CALL, SSTV, MSK144, EME, and more).
- **Solar Propagation Ticker**: Periodically fetches solar indices (Solar Flux, Sunspots, Solar Wind, and day/night HF conditions) and displays them in an animated header ticker alongside Sysop announcements.
- **Historical Search**: Queries the MariaDB archive by DX callsign, comment keywords, band, or mode, with quick-filter buttons for common bands and modes.
- **Connected Stations View**: Queries the DXSpider cluster on demand to display currently connected users and nodes with RTT and average latency metrics.
- **Authenticated Operator Tools (v1.6)**: Registered operators—approved by a Sysop via Telegram—can log in to submit DX spots directly to the cluster through persistent Telnet sessions and exchange real-time direct messages with other online operators.
- **Telegram Bot & Multi-Sysop Console**: Provides public lookup commands (`/solar`, `/dx`, `/users`, `/statc`) and restricted Sysop management commands (`/pending`, `/approve`, `/reject`, `/ban`, `/unban`, `/broadcast`, `/clearticker`, `/status`).

---

## Architecture Overview

The platform is organized into five cooperating components:

1. **Collector Daemon (`collector.py`)**: Maintains a persistent Telnet connection to the DXSpider node, normalizes and classifies incoming spots using `bands.json` and `modes.json`, filters banned spotters (`banned.json`), updates the live `spots.json` buffer, and archives spots to MariaDB.
2. **REST API Server (`api_server.py`)**: Multi-threaded HTTP microservice on port `8080` handling historical queries, live cluster user lookups, anonymous monthly visitor statistics, operator authentication, persistent per-user Telnet sessions for spot submission, and operator chat.
3. **Solar & Announcement Ticker (`soltick.py`)**: Scheduled script that retrieves solar propagation XML data, processes time-limited Sysop announcements (`message.txt`), and writes `ticker.txt`.
4. **Telegram Bot (`telegram_bot.py`)**: Standalone long-polling bot providing public cluster queries and Sysop administration tools.
5. **Web Frontend (`resources/index.html`)**: Dark-themed Bootstrap 5 SPA served by Nginx, polling live spots and solar data while proxying `/api/` requests to the backend.

---

## Documentation

For installation instructions, Python virtual environment setup, MariaDB schemas, systemd unit files, Nginx configuration, and Telegram BotFather setup, see the technical documentation in `docs/`:

- **English**: [Technical & Setup Guide (v1.6)](docs/technical-doc-v1.6.md)
- **Italiano**: [Guida Tecnica e di Installazione (v1.6)](docs/technical-doc-v1.6.it.md)

---

## License

DX Viewer is free software distributed under the **GNU General Public License v3.0 (GNU GPLv3)**. Copyright © 2026 IU4QTF. You are free to use, modify, and redistribute this software provided that the source code remains open under the same license.
