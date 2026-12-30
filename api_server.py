#!/usr/bin/env python3
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import hashlib
import html
import json
import mysql.connector
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(BASE_DIR, "config.json"), "r", encoding="utf-8") as f:
    config = json.load(f)

DB_CONFIG = config["db"]
CONNECTOR_CFG = config.get("connector", {})
APP_CFG = config.get("app", {})
TELEGRAM_CFG = config.get("telegram", {})

SESSION_COOKIE_NAME = "dxv_session"
SESSION_TTL_DAYS = 7
TELNET_IDLE_TIMEOUT = 120  # seconds without heartbeat before closing Telnet session
ONLINE_WINDOW_SECONDS = 90

USERS_CACHE_TTL = 10  # seconds
_users_cache_lock = threading.Lock()
_users_cache = {"ts": 0.0, "data": []}


def _get_ephemeral_who_call():
    conn_call = str(CONNECTOR_CFG.get("call", "")).strip().upper()
    app_call = str(APP_CFG.get("call", "")).strip().upper()
    raw = conn_call or app_call
    if not raw:
        raise ValueError("Missing 'connector.call' (or 'app.call') in config.json")
    base = raw.split("-", 1)[0]
    candidate = f"{base}-98"
    return f"{base}-97" if candidate == conn_call else candidate


def _extract_admin_ids(tg_cfg):
    raw_admins = tg_cfg.get("admin_ids", [])
    if not isinstance(raw_admins, list):
        raw_admins = [raw_admins]
    ids = set()
    for item in raw_admins:
        if isinstance(item, str) and "," in item:
            for sub in item.split(","):
                try:
                    ids.add(int(sub.strip()))
                except ValueError:
                    pass
        else:
            try:
                ids.add(int(item))
            except (ValueError, TypeError):
                pass
    return ids


ADMIN_IDS = _extract_admin_ids(TELEGRAM_CFG)
TELEGRAM_TOKEN = TELEGRAM_CFG.get("token", "")


def notify_admins_telegram(text_html):
    """Send an asynchronous notification to the Sysops configured in config.json."""
    if not TELEGRAM_TOKEN or TELEGRAM_TOKEN == "YOUR_TELEGRAM_BOT_TOKEN" or not ADMIN_IDS:
        return

    def _worker():
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        for admin_id in ADMIN_IDS:
            try:
                data = urllib.parse.urlencode({
                    "chat_id": admin_id,
                    "text": text_html,
                    "parse_mode": "HTML"
                }).encode("utf-8")
                req = urllib.request.Request(url, data=data)
                with urllib.request.urlopen(req, timeout=5):
                    pass
            except Exception as e:
                print(f"[TG NOTIFY ERROR] admin={admin_id}: {e}")

    threading.Thread(target=_worker, daemon=True).start()


def hash_password(password):
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000)
    return f"{salt.hex()}:{dk.hex()}"


def verify_password(password, stored_hash):
    try:
        salt_hex, hash_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000)
        return secrets.compare_digest(dk, expected)
    except Exception:
        return False


def _read_until_prompt(sock, timeout=3.0):
    sock.settimeout(timeout)
    data = b""
    start = time.time()
    while (time.time() - start) < timeout:
        try:
            chunk = sock.recv(2048)
            if not chunk:
                break
            data += chunk
            if b"dxspider >" in data or b"dx>" in data or b"node>" in data:
                break
        except socket.timeout:
            break
    return data


def _is_ip(token):
    return ('.' in token or ':' in token) and any(c.isdigit() for c in token)


def _is_num_or_dash(token):
    if token == "-":
        return True
    try:
        float(token)
        return True
    except ValueError:
        return False


def fetch_cluster_users_ephemeral(cluster_host, cluster_port, temp_callsign):
    users = []
    print(f"[WHO] Query with {temp_callsign}")
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(4.0)
        s.connect((cluster_host, cluster_port))

        _read_until_prompt(s, timeout=1.5)
        s.sendall((temp_callsign + "\r\n").encode("ascii"))
        _read_until_prompt(s, timeout=3.0)
        s.sendall(b"who\r\n")

        raw = b""
        start = time.time()
        while (time.time() - start) < 4.0:
            try:
                chunk = s.recv(4096)
                if not chunk:
                    break
                raw += chunk
                if raw.count(b"dxspider >") >= 2 or raw.count(b"dx>") >= 2:
                    break
            except socket.timeout:
                break

        try:
            s.sendall(b"BYE\r\n")
        except Exception:
            pass
        s.close()

        lines = raw.decode("utf-8", errors="ignore").splitlines()
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if (
                "login:" in line.lower()
                or line.upper() == "SH/U"
                or line.upper() == "WHO"
                or temp_callsign in line
                or "dxspider >" in line
                or line.endswith("dx>")
                or line.endswith("node>")
                or ("Callsign" in line and "Type" in line)
                or line.startswith("Max:")
                or line.startswith("Please enter")
                or line.startswith("with set/")
                or line.startswith("set/homenode")
            ):
                continue

            parts = line.split()
            if len(parts) < 5:
                continue

            if _is_ip(parts[-1]):
                parts = parts[:-1]

            if len(parts) < 5:
                continue

            call = parts[0]

            if len(parts) >= 6 and parts[2] in ("EXT", "DXSP", "CCCL", "INT", "LOC"):
                dx_type = f"{parts[1]} {parts[2]}"
                idx = 3
            else:
                dx_type = parts[1]
                idx = 2

            if idx + 2 >= len(parts):
                continue

            state = parts[idx]
            idx += 1

            if idx + 1 < len(parts) and parts[idx + 1].endswith("Z"):
                started = f"{parts[idx]} {parts[idx + 1]}"
                idx += 2
            else:
                started = parts[idx]
                idx += 1

            tail = parts[idx:]
            rtt = "-"
            ave = "-"

            if len(tail) >= 2 and _is_num_or_dash(tail[-1]) and _is_num_or_dash(tail[-2]):
                rtt = tail.pop()
                ave = tail.pop()
            elif len(tail) >= 1 and _is_num_or_dash(tail[-1]) and "." in tail[-1]:
                rtt = tail.pop()

            name = " ".join(tail).strip() if tail else "-"

            users.append({
                "call": call,
                "type": dx_type,
                "state": state,
                "started": started,
                "name": name,
                "ave": ave,
                "rtt": rtt
            })

    except Exception as e:
        print(f"[API ERROR USERS] {e}")

    return users


class TelnetSessionManager:
    """Manage a persistent Telnet session to DXSpider for each logged-in user."""

    def __init__(self, host, port):
        self.host = host
        self.port = int(port)
        self._lock = threading.Lock()
        self._sessions = {}  # callsign -> {"sock": socket, "lock": Lock, "last_seen": float}
        self._reaper_thread = threading.Thread(target=self._reaper_loop, daemon=True)
        self._reaper_thread.start()

    def _open_socket(self, callsign):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5.0)
        s.connect((self.host, self.port))
        _read_until_prompt(s, timeout=1.5)
        s.sendall((callsign + "\r\n").encode("ascii", errors="ignore"))
        _read_until_prompt(s, timeout=3.0)
        return s

    def _close_socket_quietly(self, sock):
        if not sock:
            return
        try:
            sock.settimeout(1.0)
            sock.sendall(b"BYE\r\n")
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def ensure_session(self, callsign):
        with self._lock:
            entry = self._sessions.get(callsign)
            if entry is not None:
                entry["last_seen"] = time.time()
                return True

        try:
            sock = self._open_socket(callsign)
            with self._lock:
                # If another thread opened one in the meantime, close the redundant socket
                if callsign in self._sessions:
                    self._close_socket_quietly(sock)
                    self._sessions[callsign]["last_seen"] = time.time()
                else:
                    self._sessions[callsign] = {
                        "sock": sock,
                        "lock": threading.Lock(),
                        "last_seen": time.time()
                    }
            print(f"[TELNET] Session opened for {callsign}")
            return True
        except Exception as e:
            print(f"[TELNET ERROR] Failed to open session for {callsign}: {e}")
            return False

    def touch(self, callsign):
        with self._lock:
            entry = self._sessions.get(callsign)
            if entry is not None:
                entry["last_seen"] = time.time()
                return True
        return self.ensure_session(callsign)

    def close_session(self, callsign):
        with self._lock:
            entry = self._sessions.pop(callsign, None)
        if entry:
            with entry["lock"]:
                self._close_socket_quietly(entry["sock"])
            print(f"[TELNET] Session closed for {callsign}")

    def send_spot(self, callsign, freq, dx_call, comment=""):
        clean_freq = re.sub(r"[\r\n]+", " ", str(freq)).strip()
        clean_dx = re.sub(r"[\r\n]+", " ", str(dx_call)).strip().upper()
        clean_comment = re.sub(r"[\r\n]+", " ", str(comment)).strip()

        if not clean_freq or not clean_dx:
            return False, "Frequency and DX Call are required."

        cmd = f"DX {clean_freq} {clean_dx}"
        if clean_comment:
            cmd += f" {clean_comment}"
        cmd += "\r\n"

        if not self.ensure_session(callsign):
            return False, "Unable to open Telnet session to the cluster."

        with self._lock:
            entry = self._sessions.get(callsign)
        if not entry:
            return False, "Telnet session unavailable."

        with entry["lock"]:
            for attempt in range(2):
                try:
                    entry["sock"].settimeout(4.0)
                    # Drain any pending non-blocking buffer before sending
                    try:
                        entry["sock"].setblocking(False)
                        while entry["sock"].recv(4096):
                            pass
                    except Exception:
                        pass
                    finally:
                        entry["sock"].setblocking(True)
                        entry["sock"].settimeout(4.0)

                    entry["sock"].sendall(cmd.encode("ascii", errors="ignore"))
                    reply = _read_until_prompt(entry["sock"], timeout=2.0).decode("utf-8", errors="ignore").strip()
                    entry["last_seen"] = time.time()
                    return True, reply
                except Exception as e:
                    print(f"[TELNET WARN] Spot send failed for {callsign} (attempt {attempt+1}): {e}")
                    self._close_socket_quietly(entry["sock"])
                    if attempt == 0:
                        try:
                            entry["sock"] = self._open_socket(callsign)
                        except Exception as re_err:
                            print(f"[TELNET ERROR] Reconnect failed for {callsign}: {re_err}")
                            break
            return False, "Communication error with DXSpider cluster."

    def _reaper_loop(self):
        while True:
            time.sleep(30)
            now = time.time()
            expired = []
            with self._lock:
                for callsign, entry in list(self._sessions.items()):
                    if (now - entry["last_seen"]) > TELNET_IDLE_TIMEOUT:
                        expired.append((callsign, self._sessions.pop(callsign)))
            for callsign, entry in expired:
                with entry["lock"]:
                    self._close_socket_quietly(entry["sock"])
                print(f"[TELNET] Session expired due to inactivity: {callsign}")


TELNET_MGR = TelnetSessionManager(
    CONNECTOR_CFG.get("host", "localhost"),
    CONNECTOR_CFG.get("port", 8000)
)


class APIHandler(BaseHTTPRequestHandler):

    def _send_json(self, status_code, payload, extra_headers=None):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _get_client_ip(self):
        real_ip = self.headers.get("X-Real-IP")
        if real_ip:
            return real_ip.strip()
        forwarded_for = self.headers.get("X-Forwarded-For")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
        return self.client_address[0]

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 65536:
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def _get_session_token(self):
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_hdr)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _get_authenticated_callsign(self):
        token = self._get_session_token()
        if not token:
            return None
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)
            sql = """
                SELECT s.callsign
                FROM user_sessions s
                JOIN users u ON u.callsign = s.callsign
                WHERE s.token = %s
                  AND s.expires_at > NOW()
                  AND u.status = 'approved'
                LIMIT 1
            """
            cursor.execute(sql, (token,))
            row = cursor.fetchone()
            cursor.close()
            conn.close()
            return row["callsign"] if row else None
        except Exception as e:
            print(f"[API ERROR AUTH] {e}")
            return None

    def _get_app_metadata(self):
        return {
            "title": APP_CFG.get("title", "DX Viewer"),
            "version": str(APP_CFG.get("version", "1.6")),
            "call": APP_CFG.get("call", "")
        }

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed_url = urlparse(self.path)

        if parsed_url.path == "/api/search":
            params = parse_qs(parsed_url.query)
            dx = params.get("dx", [""])[0].strip()
            comment = params.get("comment", [""])[0].strip()
            band = params.get("band", [""])[0].strip()
            mode = params.get("mode", [""])[0].strip()
            try:
                limit = min(int(params.get("limit", [100])[0]), 500)
            except ValueError:
                limit = 100

            results = self.query_db(dx, comment, band, mode, limit)
            self._send_json(200, results)

        elif parsed_url.path == "/api/users":
            now = time.time()
            with _users_cache_lock:
                if (now - _users_cache["ts"]) < USERS_CACHE_TTL and _users_cache["data"]:
                    users_data = _users_cache["data"]
                else:
                    host = CONNECTOR_CFG["host"]
                    port = int(CONNECTOR_CFG["port"])
                    try:
                        who_call = _get_ephemeral_who_call()
                        users_data = fetch_cluster_users_ephemeral(host, port, who_call)
                    except ValueError as e:
                        print(f"[API ERROR USERS] {e}")
                        users_data = []
                    if users_data:
                        _users_cache["ts"] = time.time()
                        _users_cache["data"] = users_data
            self._send_json(200, users_data)

        elif parsed_url.path == "/api/visit":
            client_ip = self._get_client_ip()
            ok = self.record_visit(client_ip)
            self._send_json(200, {"ok": ok})

        elif parsed_url.path == "/api/stats":
            stats = self.get_monthly_stats()
            self._send_json(200, stats)

        elif parsed_url.path == "/api/me":
            callsign = self._get_authenticated_callsign()
            payload = {
                "authenticated": bool(callsign),
                "callsign": callsign,
                "app": self._get_app_metadata()
            }
            self._send_json(200, payload)

        elif parsed_url.path == "/api/messages":
            callsign = self._get_authenticated_callsign()
            if not callsign:
                self._send_json(401, {"ok": False, "error": "Not authenticated"})
                return
            params = parse_qs(parsed_url.query)
            peer = params.get("with", [""])[0].strip().upper()
            if not peer:
                self._send_json(400, {"ok": False, "error": "Missing 'with' parameter"})
                return
            messages = self.get_conversation(callsign, peer)
            self._send_json(200, {"ok": True, "messages": messages})

        else:
            self.send_error(404, "Endpoint not found")

    def do_POST(self):
        parsed_url = urlparse(self.path)

        if parsed_url.path == "/api/register":
            self.handle_register()
        elif parsed_url.path == "/api/login":
            self.handle_login()
        elif parsed_url.path == "/api/logout":
            self.handle_logout()
        elif parsed_url.path == "/api/heartbeat":
            self.handle_heartbeat()
        elif parsed_url.path == "/api/spot":
            self.handle_spot()
        elif parsed_url.path == "/api/messages":
            self.handle_send_message()
        else:
            self.send_error(404, "Endpoint not found")

    def handle_register(self):
        data = self._read_json_body()
        if not data:
            self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
            return

        callsign = str(data.get("callsign", "")).strip().upper()
        password = str(data.get("password", ""))

        if not re.match(r"^[A-Z0-9/]{3,20}$", callsign):
            self._send_json(400, {"ok": False, "error": "Invalid callsign (3-20 alphanumeric characters)."})
            return
        if len(password) < 6:
            self._send_json(400, {"ok": False, "error": "Password must be at least 6 characters long."})
            return

        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT status FROM users WHERE callsign = %s", (callsign,))
            existing = cursor.fetchone()
            if existing:
                cursor.close()
                conn.close()
                if existing["status"] == "pending":
                    self._send_json(409, {"ok": False, "error": "Callsign already registered and pending approval."})
                elif existing["status"] == "rejected":
                    self._send_json(403, {"ok": False, "error": "Registration not authorized for this callsign."})
                else:
                    self._send_json(409, {"ok": False, "error": "Callsign already registered."})
                return

            pw_hash = hash_password(password)
            cursor.execute(
                "INSERT INTO users (callsign, password_hash, status) VALUES (%s, %s, 'pending')",
                (callsign, pw_hash)
            )
            conn.commit()
            cursor.close()
            conn.close()

            safe_call = html.escape(callsign)
            notify_admins_telegram(
                f"🆕 <b>New registration request</b>\n\n"
                f"Callsign: <b>{safe_call}</b>\n"
                f"Use <code>/approve {safe_call}</code> to enable or <code>/reject {safe_call}</code> to deny."
            )

            self._send_json(201, {
                "ok": True,
                "message": "Registration submitted. Please wait for Sysop approval before logging in."
            })
        except Exception as e:
            print(f"[API ERROR REGISTER] {e}")
            self._send_json(500, {"ok": False, "error": "Internal error during registration."})

    def handle_login(self):
        data = self._read_json_body()
        if not data:
            self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
            return

        callsign = str(data.get("callsign", "")).strip().upper()
        password = str(data.get("password", ""))

        if not callsign or not password:
            self._send_json(400, {"ok": False, "error": "Please enter callsign and password."})
            return

        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT callsign, password_hash, status FROM users WHERE callsign = %s LIMIT 1",
                (callsign,)
            )
            user = cursor.fetchone()

            if not user or not verify_password(password, user["password_hash"]):
                cursor.close()
                conn.close()
                self._send_json(401, {"ok": False, "error": "Invalid credentials."})
                return

            if user["status"] == "pending":
                cursor.close()
                conn.close()
                self._send_json(403, {"ok": False, "error": "Account pending Sysop approval."})
                return

            if user["status"] != "approved":
                cursor.close()
                conn.close()
                self._send_json(403, {"ok": False, "error": "Account not enabled."})
                return

            token = secrets.token_hex(32)
            cursor.execute(
                "INSERT INTO user_sessions (token, callsign, expires_at) VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL %s DAY))",
                (token, callsign, SESSION_TTL_DAYS)
            )
            cursor.execute("UPDATE users SET last_seen = NOW() WHERE callsign = %s", (callsign,))
            conn.commit()
            cursor.close()
            conn.close()

            # Open persistent Telnet session with the user's callsign
            telnet_ok = TELNET_MGR.ensure_session(callsign)

            cookie_val = (
                f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
                f"Max-Age={SESSION_TTL_DAYS * 86400}"
            )
            self._send_json(
                200,
                {"ok": True, "callsign": callsign, "telnet_connected": telnet_ok},
                extra_headers=[("Set-Cookie", cookie_val)]
            )
        except Exception as e:
            print(f"[API ERROR LOGIN] {e}")
            self._send_json(500, {"ok": False, "error": "Internal error during login."})

    def handle_logout(self):
        token = self._get_session_token()
        callsign = self._get_authenticated_callsign()

        if token:
            try:
                conn = mysql.connector.connect(**DB_CONFIG)
                cursor = conn.cursor()
                cursor.execute("DELETE FROM user_sessions WHERE token = %s", (token,))
                if callsign:
                    cursor.execute("UPDATE users SET last_seen = NULL WHERE callsign = %s", (callsign,))
                conn.commit()
                cursor.close()
                conn.close()
            except Exception as e:
                print(f"[API ERROR LOGOUT] {e}")

        if callsign:
            TELNET_MGR.close_session(callsign)

        clear_cookie = f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", clear_cookie)])

    def handle_heartbeat(self):
        callsign = self._get_authenticated_callsign()
        if not callsign:
            self._send_json(401, {"ok": False, "error": "Not authenticated"})
            return

        TELNET_MGR.touch(callsign)

        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("UPDATE users SET last_seen = NOW() WHERE callsign = %s", (callsign,))
            conn.commit()

            cursor.execute(
                """
                SELECT callsign
                FROM users
                WHERE status = 'approved'
                  AND last_seen >= (NOW() - INTERVAL %s SECOND)
                ORDER BY callsign ASC
                """,
                (ONLINE_WINDOW_SECONDS,)
            )
            online_users = [row["callsign"] for row in cursor.fetchall()]

            cursor.execute(
                """
                SELECT sender_call, COUNT(*) AS cnt
                FROM user_messages
                WHERE recipient_call = %s AND is_read = 0
                GROUP BY sender_call
                """,
                (callsign,)
            )
            unread_by = {row["sender_call"]: int(row["cnt"]) for row in cursor.fetchall()}
            unread_total = sum(unread_by.values())

            cursor.close()
            conn.close()

            self._send_json(200, {
                "ok": True,
                "online_users": online_users,
                "unread_total": unread_total,
                "unread_by": unread_by
            })
        except Exception as e:
            print(f"[API ERROR HEARTBEAT] {e}")
            self._send_json(500, {"ok": False, "error": "Error updating presence."})

    def handle_spot(self):
        callsign = self._get_authenticated_callsign()
        if not callsign:
            self._send_json(401, {"ok": False, "error": "You must be logged in to send a spot."})
            return

        data = self._read_json_body()
        if not data:
            self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
            return

        freq = data.get("freq", "")
        dx_call = data.get("dx_call", "")
        comment = data.get("comment", "")

        ok, msg = TELNET_MGR.send_spot(callsign, freq, dx_call, comment)
        if ok:
            self._send_json(200, {"ok": True, "reply": msg})
        else:
            self._send_json(502, {"ok": False, "error": msg})

    def get_conversation(self, me, peer):
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)

            cursor.execute(
                """
                UPDATE user_messages
                SET is_read = 1
                WHERE sender_call = %s AND recipient_call = %s AND is_read = 0
                """,
                (peer, me)
            )
            conn.commit()

            cursor.execute(
                """
                SELECT id, sender_call, recipient_call, message,
                       DATE_FORMAT(created_at, '%Y-%m-%d %H:%i') AS created_at
                FROM user_messages
                WHERE (sender_call = %s AND recipient_call = %s)
                   OR (sender_call = %s AND recipient_call = %s)
                ORDER BY id DESC
                LIMIT 50
                """,
                (me, peer, peer, me)
            )
            rows = cursor.fetchall()
            rows.reverse()

            cursor.close()
            conn.close()
            return rows
        except Exception as e:
            print(f"[API ERROR MESSAGES GET] {e}")
            return []

    def handle_send_message(self):
        callsign = self._get_authenticated_callsign()
        if not callsign:
            self._send_json(401, {"ok": False, "error": "Not authenticated"})
            return

        data = self._read_json_body()
        if not data:
            self._send_json(400, {"ok": False, "error": "Invalid JSON payload"})
            return

        recipient = str(data.get("to", "")).strip().upper()
        message = str(data.get("message", "")).strip()

        if not recipient or not message:
            self._send_json(400, {"ok": False, "error": "Recipient and message are required."})
            return
        if recipient == callsign:
            self._send_json(400, {"ok": False, "error": "You cannot send messages to yourself."})
            return
        if len(message) > 1000:
            self._send_json(400, {"ok": False, "error": "Message too long (max 1000 characters)."})
            return

        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT callsign FROM users WHERE callsign = %s AND status = 'approved' LIMIT 1",
                (recipient,)
            )
            if not cursor.fetchone():
                cursor.close()
                conn.close()
                self._send_json(404, {"ok": False, "error": "Recipient user not found or not enabled."})
                return

            cursor.execute(
                "INSERT INTO user_messages (sender_call, recipient_call, message) VALUES (%s, %s, %s)",
                (callsign, recipient, message)
            )
            conn.commit()
            cursor.close()
            conn.close()
            self._send_json(201, {"ok": True})
        except Exception as e:
            print(f"[API ERROR MESSAGES POST] {e}")
            self._send_json(500, {"ok": False, "error": "Error sending message."})

    def query_db(self, dx, comment, band, mode, limit):
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)

            sql = "SELECT spotter, frequency, dx_call, comment, DATE_FORMAT(spot_time, '%Y-%m-%d %H:%i') as spot_time, band, mode FROM spots WHERE 1=1"
            args = []

            if dx:
                sql += " AND dx_call LIKE %s"
                args.append(f"%{dx}%")
            if comment:
                sql += " AND comment LIKE %s"
                args.append(f"%{comment}%")
            if band:
                sql += " AND band = %s"
                args.append(band)
            if mode:
                sql += " AND mode = %s"
                args.append(mode)

            sql += " ORDER BY id DESC LIMIT %s"
            args.append(limit)

            cursor.execute(sql, args)
            rows = cursor.fetchall()

            cursor.close()
            conn.close()
            return rows
        except Exception as e:
            print(f"[API ERROR] {e}")
            return []

    def record_visit(self, client_ip):
        if not client_ip:
            return False
        try:
            ip_hash = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor()

            sql = """
                INSERT IGNORE INTO web_visits (visit_month, ip_hash)
                VALUES (DATE_FORMAT(CURDATE(), '%Y-%m'), %s)
            """
            cursor.execute(sql, (ip_hash,))
            conn.commit()

            cursor.close()
            conn.close()
            return True
        except Exception as e:
            print(f"[API ERROR VISIT] {e}")
            return False

    def get_monthly_stats(self):
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)

            sql = """
                SELECT
                    DATE_FORMAT(CURDATE(), '%Y-%m') AS month,
                    COUNT(*) AS monthly_unique_users
                FROM web_visits
                WHERE visit_month = DATE_FORMAT(CURDATE(), '%Y-%m')
            """
            cursor.execute(sql)
            row = cursor.fetchone() or {"month": "", "monthly_unique_users": 0}

            cursor.close()
            conn.close()
            return row
        except Exception as e:
            print(f"[API ERROR STATS] {e}")
            return {"month": "", "monthly_unique_users": 0, "error": str(e)}


def run(port=8080):
    server_address = ("127.0.0.1", port)
    httpd = ThreadingHTTPServer(server_address, APIHandler)
    print(f"[API SERVER v1.6] Listening on 127.0.0.1:{port}...")
    httpd.serve_forever()


if __name__ == "__main__":
    run()
