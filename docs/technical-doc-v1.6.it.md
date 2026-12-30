# DX Viewer v1.6 — Guida Tecnica e di Installazione

[Read the technical guide in English](technical-doc-v1.6.md)

Questo documento fornisce il riferimento architetturale completo e le istruzioni di installazione iniziale per **DX Viewer v1.6** su Linux, standardizzato su `/opt/dxviewer` per gli script backend e l'ambiente virtuale Python, e su `/var/www` per i file statici esposti dal web server.

---

## 1. Architettura del Sistema e Moduli

DX Viewer v1.6 si compone di cinque moduli cooperanti supportati da MariaDB e serviti tramite Nginx.

### 1.1 Collector Daemon (`collector.py`)
Mantiene una connessione continua verso il nodo Telnet DXSpider configurato (`connector.host`:`connector.port`) utilizzando `connector.call`:
- **Normalizzazione e Parsing**: `clean_text()` rimuove i caratteri di controllo ASCII non stampabili, mentre `parse_line()` estrae `spotter`, `freq`, `dx`, `comment` e `time` (`HHMMZ`).
- **Classificazione Bande e Modi**: `get_band()` mappa la frequenza in kHz confrontandola con `bands.json` (dai 160m fino ai 3cm). `get_mode()` cerca prima parole chiave esplicite nel commento (`FT8`, `FT4`, `FT2`, `CW`, `SSB`, `USB`, `LSB`, `PHONE`, `RTTY`, `PSK`, `SSTV`, `JS8`, `EME`) e, in assenza di corrispondenze, confronta frequenze puntuali e intervalli definiti in `modes.json`.
- **Filtro Dinamico Spotter**: `get_banned_spotters()` monitora `banned.json` (con cache basata su `mtime`) e scarta gli spot provenienti da nominativi bannati (inclusi suffissi/prefissi come `CALL/`).
- **Persistenza Duale e Resilienza**: aggiorna il buffer circolare JSON degli ultimi 50 spot in `/var/www/spots.json` per la lettura rapida da parte del frontend e salva ogni spot nella tabella `spots` di MariaDB. In caso di disconnessione Telnet applica un backoff esponenziale da `5` secondi fino a `300` secondi, con riconnessione automatica al database.

### 1.2 Server API REST (`api_server.py`)
Server HTTP multi-thread (`ThreadingHTTPServer`) in ascolto su `127.0.0.1:8080` con supporto CORS (`Access-Control-Allow-Origin: *`).

| Metodo | Endpoint | Accesso | Descrizione |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/search` | Pubblico | Interroga `spots` con parametri `dx`, `comment`, `band`, `mode` e `limit` (max 500, ordinati per `id DESC`). |
| `GET` | `/api/users` | Pubblico | Apre una sessione Telnet estemporanea (`<BASE>-98`, oppure `<BASE>-97` se coincide con `connector.call`), esegue `who` e restituisce nodi/utenti connessi con `ave` e `rtt`. |
| `GET` | `/api/visit` | Pubblico | Calcola l'hash SHA-256 dell'IP visitatore (`X-Real-IP` / `X-Forwarded-For` / `client_address`) e registra la visita mensile in `web_visits`. |
| `GET` | `/api/stats` | Pubblico | Restituisce `monthly_unique_users` per il mese corrente (`YYYY-MM`) da `web_visits`. |
| `GET` | `/api/me` | Pubblico | Verifica il cookie `dxv_session` e restituisce lo stato di autenticazione più i metadati `app` (`title`, `version`, `call`). |
| `POST` | `/api/register` | Pubblico | Registra un nominativo (`3-20` caratteri) con hash PBKDF2-HMAC-SHA256 in stato `pending` e notifica i Sysop su Telegram. |
| `POST` | `/api/login` | Pubblico | Verifica le credenziali approvate, emette il cookie `HttpOnly` `dxv_session` (validità 7 giorni) e apre una sessione Telnet persistente. |
| `POST` | `/api/logout` | Auth | Elimina il token di sessione, azzera `last_seen` e chiude la sessione Telnet dell'utente. |
| `POST` | `/api/heartbeat` | Auth | Rinnova il timer di inattività Telnet (`120s`), aggiorna `users.last_seen` e restituisce utenti online (finestra `90s`) e messaggi non letti. |
| `POST` | `/api/spot` | Auth | Invia `DX <freq> <dx_call> <comment>` al cluster DXSpider tramite la sessione Telnet persistente dell'utente. |
| `GET` | `/api/messages` | Auth | Recupera la conversazione con `?with=<CALLSIGN>` e segna come letti i messaggi ricevuti. |
| `POST` | `/api/messages` | Auth | Invia un messaggio diretto (`to`, `message`, max 1000 caratteri) a un altro operatore approvato. |

### 1.3 Ticker Solare e Annunci (`soltick.py`)
Scarica `https://www.mapforham.com/hf-propagation/data/solar.xml`, estrae `updated`, `solarflux`, `sunspots`, `solarwind` e `calculatedconditions` filtrati per fascia oraria UTC (`day` per `06:00–17:59 UTC`, `night` per `18:00–05:59 UTC`). Se presente `/var/www/message.txt`, verifica l'eventuale intestazione `TTL: <ore>`, rimuove gli annunci scaduti e scrive il risultato finale in `/var/www/ticker.txt`.

### 1.4 Bot Telegram (`telegram_bot.py`)
Sviluppato usando esclusivamente la libreria standard `urllib` (long polling), senza dipendenze esterne. I messaggi HTML in uscita vengono suddivisi sulle interruzioni di riga a `MAX_TG_MSG_LEN = 3800` caratteri per restare sotto il limite di `4.096` caratteri del metodo `sendMessage` delle Telegram Bot API. I comandi amministrativi verificano l'ID del mittente in `ADMIN_IDS`.

| Comando | Accesso | Descrizione |
| :--- | :--- | :--- |
| `/solar`, `/prop` | Pubblico | Mostra indici solari, condizioni HF ed eventuali annunci attivi del Sysop. |
| `/dx <call/prefix>` | Pubblico | Restituisce gli ultimi 10 spot per un nominativo o prefisso. |
| `/users`, `/who` | Pubblico | Elenca stazioni e nodi attualmente connessi al cluster DXSpider. |
| `/statc` | Pubblico | Mostra i visitatori web unici dall'inizio del mese tramite `/api/stats`. |
| `/info`, `/about` | Pubblico | Mostra versione, nominativo Sysop, nodo cluster connesso e licenza. |
| `/help`, `/start` | Pubblico | Mostra il menu dei comandi (ai Sysop mostra anche i comandi amministrativi). |
| `/pending` | Sysop | Elenca le registrazioni operatori in attesa di approvazione. |
| `/approve <CALL>` | Sysop | Approva un operatore in attesa abilitandolo al login e all'invio spot. |
| `/reject <CALL>` | Sysop | Rifiuta o disabilita un account revocando eventuali sessioni attive. |
| `/ban <CALL>` | Sysop | Aggiunge uno spotter a `banned.json`. |
| `/unban <CALL>` | Sysop | Rimuove uno spotter da `banned.json`. |
| `/banlist` | Sysop | Mostra l'elenco degli spotter attualmente bannati. |
| `/broadcast <TTL_ore> <msg>` | Sysop | Scrive `message.txt` con TTL (`0` per permanente) e forza l'esecuzione di `soltick.py`. |
| `/clearticker` | Sysop | Elimina `message.txt` e rigenera immediatamente `ticker.txt`. |
| `/status` | Sysop | Verifica lo stato di API (`127.0.0.1:8080`), `ticker.txt`, `spots.json`, `message.txt`, `banned.json` e utenti in attesa. |

### 1.5 Frontend Web (`index.html`)
SPA Bootstrap 5 in tema scuro servita da `/var/www/index.html`. Esegue il polling di `spots.json` ogni `3` secondi e di `ticker.txt` ogni `60` secondi, invia `/api/visit` su `DOMContentLoaded` ed esegue `/api/heartbeat` ogni `30` secondi quando autenticato (`5` secondi mentre la finestra Chat è aperta).

---

## 2. Installazione Iniziale e Deployment

### 2.1 Prerequisiti e Struttura Cartelle
Installa i pacchetti di sistema su Debian/Ubuntu (o distribuzione Linux equivalente):

```bash
apt update
apt install -y python3 python3-venv python3-pip mariadb-server nginx
```

Prepara le directory standardizzate:

```bash
mkdir -p /opt/dxviewer /var/www
```

Copia tutti i file backend (`collector.py`, `api_server.py`, `soltick.py`, `telegram_bot.py`, `bands.json`, `modes.json`, `requirements.txt`) in `/opt/dxviewer/`, copia `config_example.json` in `/opt/dxviewer/config.json` personalizzando i valori e copia `resources/index.html` in `/var/www/index.html`.

### 2.2 Ambiente Virtuale Python (`venv`)
Crea l'ambiente virtuale direttamente dentro `/opt/dxviewer` e installa le dipendenze da `requirements.txt` (`mysql-connector-python==26.7.0`, che richiede Python 3.10 o successivo):

```bash
python3 -m venv /opt/dxviewer
/opt/dxviewer/bin/pip install --upgrade pip
/opt/dxviewer/bin/pip install -r /opt/dxviewer/requirements.txt
```

### 2.3 Configurazione MariaDB e Tabelle
Crea il database `dxviewer`, l'utente dedicato e tutte le tabelle richieste (`spots`, `web_visits`, `users`, `user_sessions`, `user_messages`). Sostituisci `<db_password>` con una password sicura coerente con `config.json`:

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

### 2.4 Creazione del Bot Telegram con BotFather
DX Viewer utilizza un Bot Telegram per le query pubbliche e per le notifiche/approvazioni dei Sysop. Per crearlo e configurarlo:

1. **Crea il bot**: Apri Telegram, cerca l'account ufficiale `@BotFather` e segui la procedura descritta nella documentazione ufficiale di Telegram (`core.telegram.org/bots` e `core.telegram.org/bots/features#botfather`).
2. **Copia il token di autenticazione**: Al termine della creazione, `@BotFather` rilascia un token univoco per le HTTP API (documentato in `core.telegram.org/bots/api`). Copialo nel campo `telegram.token` di `/opt/dxviewer/config.json` e conservalo riservatamente.
3. **Configura gli `admin_ids`**: Inserisci gli ID numerici Telegram dei Sysop autorizzati in `telegram.admin_ids` dentro `config.json` (come array JSON o stringa separata da virgole).
4. **Avvia e richiama il bot**: Quando il servizio `dx-bot.service` è attivo, apri la chat del bot su Telegram tramite il suo `@username` e invia `/start` o `/help` per verificare la connessione e consultare i comandi disponibili.

### 2.5 File di Configurazione (`/opt/dxviewer/config.json`)
Copia `config_example.json` in `/opt/dxviewer/config.json` e compilalo seguendo questo schema:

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

> **Nota importante su `connector.call`:** Imposta un SSID dedicato (ad esempio `YOURCALL-99`) per il demone collector, diverso dal tuo nominativo personale (`YOURCALL`). Se il collector e un utente autenticato dal sito si collegano allo stesso nodo DXSpider con lo stesso identico nominativo privo di SSID, il nodo può rilevare un conflitto di sessione e applicare un blocco temporaneo.

### 2.6 Servizi Systemd e Cron
Copia le unit systemd già pronte da `resources/` (`dx-collector.service`, `dx-api.service`, `dx-bot.service`) in `/etc/systemd/system/`, oppure creale con il contenuto seguente:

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

Ricarica systemd e abilita i servizi:

```bash
systemctl daemon-reload
systemctl enable --now dx-collector.service dx-api.service dx-bot.service
```

Pianifica `soltick.py` via cron (`crontab -e`) per aggiornare i dati solari ogni 15 minuti:

```bash
*/15 * * * * /opt/dxviewer/bin/python3 /opt/dxviewer/soltick.py >/dev/null 2>&1
```

### 2.7 Configurazione Reverse Proxy Nginx
Assicurati che il sito Nginx punti a `/var/www` come document root e aggiungi il seguente blocco `/api/` all'interno della configurazione `server { ... }` per inoltrare le richieste verso `api_server.py` sulla porta `8080`, preservando gli header dell'IP reale del client per `/api/visit`:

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

Verifica la sintassi e ricarica Nginx:

```bash
nginx -t && systemctl reload nginx
```
