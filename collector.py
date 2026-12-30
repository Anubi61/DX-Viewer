import socket
import re
import json
import time
import mysql.connector
import os


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(BASE_DIR, "config.json"), "r", encoding="utf-8") as f:
    config = json.load(f)


HOST = config["connector"]["host"]
PORT = int(config["connector"]["port"])
CALLSIGN = config["connector"]["call"]
DB_CONFIG = config["db"]
WWW_DATA = config["www"]["path"]
SCRIPTS_PATH = config["scripts"]["env"]
BANNED_FILE = os.path.join(SCRIPTS_PATH, "banned.json")

_banned_cache = set()
_banned_mtime = None

spots = []
# Dynamically load bands from bands.json at startup
BANDS_CONFIG = []
BANDS_FILE = os.path.join(BASE_DIR, "bands.json")

try:
    with open(BANDS_FILE, "r", encoding="utf-8") as f:
        BANDS_CONFIG = json.load(f)
except Exception as e:
    print(f"Error loading bands.json: {e}")


def get_banned_spotters():
    global _banned_cache, _banned_mtime
    if not os.path.exists(BANNED_FILE):
        if _banned_mtime is not None:
            _banned_cache = set()
            _banned_mtime = None
        return _banned_cache

    try:
        mtime = os.path.getmtime(BANNED_FILE)
        if mtime != _banned_mtime:
            with open(BANNED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                _banned_cache = {str(c).strip().upper() for c in data if str(c).strip()}
            else:
                _banned_cache = set()
            _banned_mtime = mtime
            print(f"[FILTER] Loaded banned.json ({len(_banned_cache)} callsigns).")
    except Exception as e:
        print(f"[FILTER ERROR] Unable to read {BANNED_FILE}: {e}")

    return _banned_cache


def is_spotter_banned(spotter):
    if not spotter:
        return False
    call = spotter.strip().upper()
    banned = get_banned_spotters()
    for b in banned:
        if call == b or call.startswith(b + "/"):
            return True
    return False


def get_band(freq_str):
    try:
        f = float(freq_str)
        for item in BANDS_CONFIG:
            if item["min_khz"] <= f <= item["max_khz"]:
                return item["band"]
    except (ValueError, TypeError):
        pass
    return "Other"


# Load frequency/mode mapping from external file
MODES_FILE = os.path.join(BASE_DIR, "modes.json")
try:
    with open(MODES_FILE, "r", encoding="utf-8") as f:
        MODES_DATA = json.load(f)["modes"]
except Exception as e:
    print(f"[WARN] Unable to load modes.json: {e}")
    MODES_DATA = []


def get_mode(freq_str, comment):
    comment_upper = comment.upper()

    # 1. Explicit parsing from comment (override)
    if "FT8" in comment_upper: return "FT8"
    if "FT4" in comment_upper: return "FT4"
    if "FT2" in comment_upper: return "FT2"
    if "CW" in comment_upper: return "CW"
    if any(m in comment_upper for m in ["SSB", "USB", "LSB", "PHONE"]): return "SSB"
    if "RTTY" in comment_upper: return "RTTY"
    if "PSK" in comment_upper: return "PSK"
    if "SSTV" in comment_upper: return "SSTV"
    if "JS8" in comment_upper: return "JS8CALL"
    if "EME" in comment_upper: return "EME"

    # 2. Fallback to ranges and spots defined in modes.json
    try:
        f = float(freq_str)

        # Scan all definitions in modes.json
        for mode_entry in MODES_DATA:
            mode_id = mode_entry.get("id")

            # Check single spot frequencies (e.g. FT8, WSPR with tolerance)
            if "spots" in mode_entry:
                for spot in mode_entry["spots"]:
                    tol = spot.get("tol", 1.0)
                    if abs(f - spot["freq"]) <= tol:
                        return mode_id

            # Check frequency ranges (e.g. CW, SSB, DIGI)
            if "ranges" in mode_entry:
                for r in mode_entry["ranges"]:
                    if r["min"] <= f <= r["max"]:
                        return mode_id

    except ValueError:
        pass

    return "OTHER"


def clean_text(text):
    return re.sub(r'[\x00-\x09\x0b-\x1f\x7f-\xff]', '', text)


def parse_line(line):
    line = clean_text(line).strip()
    pattern = r"^DX\s+de\s+([A-Za-z0-9\/]+):\s+([\d\.]+)\s+([A-Za-z0-9\/]+)\s*(.*?)\s+(\d{4}Z)"
    m = re.search(pattern, line, re.IGNORECASE)
    if m:
        freq = m.group(2)
        comment = m.group(4).strip()
        return {
            "spotter": m.group(1),
            "freq": freq,
            "dx": m.group(3),
            "comment": comment,
            "time": m.group(5),
            "band": get_band(freq),
            "mode": get_mode(freq, comment)
        }
    return None


def save_to_db(db_conn, spot):
    try:
        cursor = db_conn.cursor()
        query = """
            INSERT INTO spots (spotter, frequency, dx_call, comment, spot_time, band, mode)
            VALUES (%s, %s, %s, %s, NOW(), %s, %s)
        """
        cursor.execute(query, (spot['spotter'], spot['freq'], spot['dx'], spot['comment'], spot['band'], spot['mode']))
        db_conn.commit()
        cursor.close()
    except Exception as e:
        print(f"[DB ERROR] MariaDB write error: {e}")


def main():
    global spots

    # Connect to DB
    try:
        db = mysql.connector.connect(**DB_CONFIG)
        print("[DB] Connected to MariaDB.")
    except Exception as e:
        print(f"[DB] Unable to connect to MariaDB: {e}")
        return

    retry_delay = 5
    max_retry_delay = 300  # Maximum 5-minute wait cap

    while True:
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(20)
            print(f"[TELNET] Connecting to {HOST}:{PORT}...")
            s.connect((HOST, PORT))
            print("[TELNET] Connected. Sending callsign...")

            s.sendall(f"{CALLSIGN}\r\n".encode('ascii'))
            buffer = ""

            # Connection succeeded, reset backoff delay
            retry_delay = 5

            while True:
                try:
                    data = s.recv(4096).decode('ascii', errors='ignore')
                    if not data:
                        print("[TELNET] Connection closed by remote server.")
                        break
                    buffer += data

                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        clean_l = clean_text(line)

                        if "DX de" in clean_l:
                            spot = parse_line(clean_l)
                            if spot:
                                if is_spotter_banned(spot['spotter']):
                                    print(f"[FILTER] Dropped spot from banned spotter: {spot['spotter']} ({spot['dx']} on {spot['freq']})")
                                    continue

                                spots.insert(0, spot)
                                spots = spots[:50]
                                with open(f"{WWW_DATA}/spots.json", "w") as f:
                                    json.dump(spots, f, indent=2)

                                # Verify and safely reconnect to DB if dropped
                                try:
                                    if not db.is_connected():
                                        db.reconnect(attempts=3, delay=2)
                                    save_to_db(db, spot)
                                except Exception as dbe:
                                    print(f"[DB ERROR] Unable to write to DB: {dbe}")

                                print(f"[SPOT] {spot['dx']} [{spot['band']}/{spot['mode']}] on {spot['freq']} kHz")

                except socket.timeout:
                    # Keep-alive heartbeat
                    try:
                        s.sendall(b"\r\n")
                    except Exception:
                        break

        except Exception as e:
            print(f"[SOCKET ERROR] {e}")

        finally:
            if s:
                try:
                    s.close()
                except Exception:
                    pass

        # Exponential backoff with cap to avoid overloading the system
        print(f"[TELNET] Reconnecting in {retry_delay} seconds...")
        time.sleep(retry_delay)
        retry_delay = min(retry_delay * 2, max_retry_delay)

        # Check DB health during network disconnections
        try:
            if not db.is_connected():
                db.reconnect(attempts=3, delay=2)
        except Exception:
            pass


if __name__ == "__main__":
    main()
