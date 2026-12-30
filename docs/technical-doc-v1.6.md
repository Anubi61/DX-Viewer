# DX Viewer v1.6 — Technical & Setup Guide

[Leggi la guida tecnica in Italiano](technical-doc-v1.6.it.md)

This document provides the complete architectural reference and initial deployment instructions for **DX Viewer v1.6** on Linux, standardized on `/opt/dxviewer` for backend scripts and the Python virtual environment, and `/var/www` for web-facing static assets.

---

## 1. System Architecture & Modules

DX Viewer v1.6 consists of five cooperating components backed by MariaDB and served behind Nginx.

### 1.1 Collector Daemon (`collector.py`)
Listens continuously on the configured DXSpider Telnet node (`connector.host`:`connector.port`) using `connector.call`:
- **Normalization & Parsing**: `clean_text()` strips non-printable ASCII control characters, while `parse_line()` extracts `spotter`, `freq`, `dx`, `comment`, and `time` (`HHMMZ`).
- **Band & Mode Classification**: `get_band()` maps frequencies (kHz) against `bands.json` (160m through 3cm). `get_mode()` checks explicit keywords in the spot comment first (`FT8`, `FT4`, `FT2`, `CW`, `SSB`, `USB`, `LSB`, `PHONE`, `RTTY`, `PSK`, `SSTV`, `JS8`, `EME`) and falls back to point frequencies and ranges in `modes.json`.
- **Dynamic Spotter Filtering**: `get_banned_spotters()` monitors `banned.json` (mtime-cached) and discards spots from banned callsigns (including prefix/suffix matches such as `CALL/`).
- **Dual Persistence & Resilience**: Maintains a 50-spot circular JSON buffer at `/var/www/spots.json` for low-latency frontend polling and inserts every spot into the MariaDB `spots` table. Telnet disconnections trigger exponential backoff from `5` seconds up to `300` seconds, with automatic database reconnection.

### 1.2 REST API Server (`api_server.py`)
Multi-threaded HTTP server (`ThreadingHTTPServer`) listening on `127.0.0.1:8080` with CORS enabled (`Access-Control-Allow-Origin: *`).

| Method | Endpoint | Access | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/search` | Public | Queries `spots` with `dx`, `comment`, `band`, `mode`, and `limit` (max 500, ordered by `id DESC`). |
| `GET` | `/api/users` | Public | Opens an ephemeral Telnet session (`<BASE>-98`, or `<BASE>-97` if it matches `connector.call`), runs `who`, and returns connected nodes/users with `ave` and `rtt`. |
| `GET` | `/api/visit` | Public | Hashes visitor IP (`X-Real-IP` / `X-Forwarded-For` / `client_address`) with SHA-256 and records monthly unique visits in `web_visits`. |
| `GET` | `/api/stats` | Public | Returns `monthly_unique_users` for the current `YYYY-MM` from `web_visits`. |
| `GET` | `/api/me` | Public | Checks `dxv_session` cookie and returns authentication state plus `app` metadata (`title`, `version`, `call`). |
| `POST` | `/api/register` | Public | Registers a callsign (`3-20` chars) with PBKDF2-HMAC-SHA256 password hash in `pending` state and notifies Sysops on Telegram. |
| `POST` | `/api/login` | Public | Verifies approved credentials, issues a 7-day `HttpOnly` `dxv_session` cookie, and opens a persistent Telnet session. |
| `POST` | `/api/logout` | Auth | Deletes session token, clears `last_seen`, and closes the user's Telnet session. |
| `POST` | `/api/heartbeat` | Auth | Refreshes Telnet idle timer (`120s` timeout), updates `users.last_seen`, and returns online users (`90s` window) and unread counts. |
| `POST` | `/api/spot` | Auth | Sends `DX <freq> <dx_call> <comment>` over the user's persistent Telnet session to the DXSpider cluster. |
| `GET` | `/api/messages` | Auth | Retrieves conversation with `?with=<CALLSIGN>` and marks incoming messages as read. |
| `POST` | `/api/messages` | Auth | Sends a direct message (`to`, `message`, max 1000 chars) to another approved operator. |

### 1.3 Solar & Announcement Ticker (`soltick.py`)
Fetches `https://www.mapforham.com/hf-propagation/data/solar.xml`, extracts `updated`, `solarflux`, `sunspots`, `solarwind`, and `calculatedconditions` filtered by UTC time slot (`day` for `06:00–17:59 UTC`, `night` for `18:00–05:59 UTC`). If `/var/www/message.txt` exists, it parses an optional `TTL: <hours>` header, removes expired announcements, and writes the combined output to `/var/www/ticker.txt`.

### 1.4 Telegram Bot (`telegram_bot.py`)
Implemented using Python's standard `urllib` library (long polling) with no external Telegram SDKs. Outgoing HTML messages are split on line boundaries at `MAX_TG_MSG_LEN = 3800` characters to stay safely below the Telegram Bot API `sendMessage` limit of `4,096` characters. Administrative commands validate the sender against `ADMIN_IDS`.

| Command | Access | Description |
| :--- | :--- | :--- |
| `/solar`, `/prop` | Public | Displays solar indices, HF propagation conditions, and active Sysop announcements. |
| `/dx <call/prefix>` | Public | Returns the latest 10 spots matching a callsign or prefix. |
| `/users`, `/who` | Public | Lists stations and nodes currently connected to the DXSpider cluster. |
| `/statc` | Public | Shows monthly unique web visitors from `/api/stats`. |
| `/info`, `/about` | Public | Displays application version, Sysop callsign, connected cluster node, and license. |
| `/help`, `/start` | Public | Shows the interactive command menu (Sysops also see admin commands). |
| `/pending` | Sysop | Lists operator registrations awaiting approval. |
| `/approve <CALL>` | Sysop | Approves a pending operator so they can log in and submit spots. |
| `/reject <CALL>` | Sysop | Rejects or disables an operator account and revokes active sessions. |
| `/ban <CALL>` | Sysop | Adds a spotter callsign to `banned.json`. |
| `/unban <CALL>` | Sysop | Removes a spotter callsign from `banned.json`. |
| `/banlist` | Sysop | Lists all currently banned spotter callsigns. |
| `/broadcast <TTL_hours> <msg>` | Sysop | Writes `message.txt` with TTL (use `0` for permanent) and triggers `soltick.py`. |
| `/clearticker` | Sysop | Deletes `message.txt` and refreshes `ticker.txt`. |
| `/status` | Sysop | Checks API server (`127.0.0.1:8080`), `ticker.txt`, `spots.json`, `message.txt`, `banned.json`, and pending users. |

### 1.5 Web Frontend (`index.html`)
Bootstrap 5 dark-theme SPA served from `/var/www/index.html`. Polls `spots.json` every `3` seconds, `ticker.txt` every `60` seconds, sends `/api/visit` once on `DOMContentLoaded`, and runs `/api/heartbeat` every `30` seconds when logged in (`5` seconds while the Chat modal is open).

---

## 2. Initial Setup & Deployment

### 2.1 Prerequisites & Directory Structure
Install system packages on Debian/Ubuntu (or equivalent Linux distribution):

```bash
apt update
apt install -y python3 python3-venv python3-pip mariadb-server nginx
```

Prepare the standardized directories:

```bash
mkdir -p /opt/dxviewer /var/www
```

Copy all backend files (`collector.py`, `api_server.py`, `soltick.py`, `telegram_bot.py`, `bands.json`, `modes.json`, `requirements.txt`) into `/opt/dxviewer/`, copy `config_example.json` to `/opt/dxviewer/config.json` and edit it with your values, and copy `resources/index.html` into `/var/www/index.html`.

### 2.2 Python Virtual Environment
Create the virtual environment directly inside `/opt/dxviewer` and install dependencies from `requirements.txt` (`mysql-connector-python==26.7.0`, which requires Python 3.10 or newer):

```bash
python3 -m venv /opt/dxviewer
/opt/dxviewer/bin/pip install --upgrade pip
/opt/dxviewer/bin/pip install -r /opt/dxviewer/requirements.txt
```

### 2.3 MariaDB Database & Schema Setup
Create the `dxviewer` database, dedicated user, and all required tables (`spots`, `web_visits`, `users`, `user_sessions`, `user_messages`). Replace `<db_password>` with a strong password matching `config.json`:

```sql
CREATE DATABASE IF NOT EXISTS `dxviewer` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'dxviewer'@'localhost' IDENTIFIED BY '<db_password>';
GRANT ALL PRIVILEGES ON `dxviewer`.* TO 'dxviewer'@'localhost';
FLUSH PRIVILEGES;

USE `dxviewer`;

CREATE TABLE IF NOT EXISTS spots (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    spot_time DATETIME NOT NULL,
    frequency VARCHAR(20) NOT NULL,
    dx_call VARCHAR(20) NOT NULL,
    spotter VARCHAR(20) NOT NULL,
    comment VARCHAR(255) DEFAULT '',
    band VARCHAR(10) DEFAULT '',
    mode VARCHAR(10) DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_dx_call (dx_call),
    INDEX idx_spot_time (spot_time),
    INDEX idx_band_mode (band, mode)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS web_visits (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    visit_month CHAR(7) NOT NULL,
    ip_hash CHAR(64) NOT NULL,
    country VARCHAR(8) DEFAULT '',
    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uniq_month_ip (visit_month, ip_hash),
    INDEX idx_visit_month (visit_month)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    callsign VARCHAR(20) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    status ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMP NULL DEFAULT NULL,
    last_seen TIMESTAMP NULL DEFAULT NULL,
    INDEX idx_status (status),
    INDEX idx_last_seen (last_seen)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_sessions (
    token VARCHAR(64) PRIMARY KEY,
    callsign VARCHAR(20) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,
    INDEX idx_callsign (callsign),
    INDEX idx_expires (expires_at),
    CONSTRAINT fk_session_user
        FOREIGN KEY (callsign) REFERENCES users(callsign)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS user_messages (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    sender_call VARCHAR(20) NOT NULL,
    recipient_call VARCHAR(20) NOT NULL,
    message TEXT NOT NULL,
    is_read TINYINT(1) NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_recipient_read (recipient_call, is_read),
    INDEX idx_conv (sender_call, recipient_call, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
```

### 2.4 Creating the Telegram Bot with BotFather
DX Viewer uses a Telegram Bot for user queries and Sysop notifications/approvals. To create and configure your bot:

1. **Create the bot**: Open Telegram, search for the official `@BotFather` account, and follow the Telegram bot creation workflow described in Telegram's official documentation (`core.telegram.org/bots` and `core.telegram.org/bots/features#botfather`).
2. **Copy the authentication token**: When `@BotFather` finishes creating your bot, it provides a unique HTTP API token (documented in `core.telegram.org/bots/api`). Copy this token into the `telegram.token` field in `/opt/dxviewer/config.json` and keep it private.
3. **Configure Sysop `admin_ids`**: Add the numeric Telegram user IDs of authorized Sysops to `telegram.admin_ids` in `config.json` (either as a JSON array or a comma-separated string).
4. **Start and call the bot**: Once `dx-bot.service` is running, open your bot's chat in Telegram using its `@username` and send `/start` or `/help` to verify connectivity and view available commands.

### 2.5 Configuration File (`/opt/dxviewer/config.json`)
Copy `config_example.json` to `/opt/dxviewer/config.json` and edit it using the following schema:

```json
{
  "connector": {
    "host": "your dxspider address",
    "port": "dxspider listen port",
    "call": "YOURCALL-99"
  },
  "db": {
    "host": "localhost",
    "user": "dxviewer",
    "password": "changeme",
    "database": "dxviewer"
  },
  "scripts": {
    "env": "/opt/dxviewer"
  },
  "www": {
    "path": "/var/www"
  },
  "telegram": {
    "token": "YOUR_TELEGRAM_BOT_TOKEN",
    "admin_ids": "1st ADMIN_ID, 2nd ADMIN_ID"
  },
  "app": {
    "title": "DX Viewer",
    "version": "1.6",
    "call": "YOURCALL"
  }
}
```

> **Important note on `connector.call`:** Use a dedicated SSID (such as `YOURCALL-99`) for the collector daemon, distinct from your personal operator callsign (`YOURCALL`). If the collector and an authenticated web user connect to the same DXSpider node with the exact same callsign without an SSID, DXSpider may reject or temporarily ban the duplicate session.

### 2.6 Systemd Services & Cron Job
Copy the ready-made unit files from `resources/` (`dx-collector.service`, `dx-api.service`, `dx-bot.service`) into `/etc/systemd/system/`, or create them with the contents below:

**`/etc/systemd/system/dx-collector.service`**

```ini
[Unit]
Description=DX Cluster Collector Service
After=network.target mariadb.service
Wants=mariadb.service

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/dxviewer
ExecStart=/opt/dxviewer/bin/python3 /opt/dxviewer/collector.py
Restart=always
RestartSec=5s

# Standard journal logging
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

**`/etc/systemd/system/dx-api.service`**

```ini
[Unit]
Description=DX Cluster REST API Server
After=network.target mariadb.service
Wants=mariadb.service

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/dxviewer
ExecStart=/opt/dxviewer/bin/python3 /opt/dxviewer/api_server.py
Restart=always
RestartSec=5s

# Standard journal logging
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

**`/etc/systemd/system/dx-bot.service`**

```ini
[Unit]
Description=DX Viewer Telegram Bot Service
After=network.target dx-api.service

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/dxviewer
ExecStart=/opt/dxviewer/bin/python3 /opt/dxviewer/telegram_bot.py
Restart=always
RestartSec=5s

# Standard journal logging
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

Reload systemd and enable all three services:

```bash
systemctl daemon-reload
systemctl enable --now dx-collector.service dx-api.service dx-bot.service
```

Configure `soltick.py` via cron (`crontab -e`) to update solar propagation data every 15 minutes:

```bash
*/15 * * * * /opt/dxviewer/bin/python3 /opt/dxviewer/soltick.py >/dev/null 2>&1
```

### 2.7 Nginx Reverse Proxy Configuration
Ensure your Nginx site serves `/var/www` as its root and add the following `/api/` block inside your `server { ... }` configuration so frontend requests are proxied to `api_server.py` on port `8080` while preserving real client IP headers for `/api/visit`:

```nginx
location /api/ {
    proxy_pass http://127.0.0.1:8080;

    proxy_set_header Host 127.0.0.1;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;

    proxy_connect_timeout 60s;
    proxy_read_timeout 60s;
}
```

Test and reload Nginx:

```bash
nginx -t && systemctl reload nginx
```
