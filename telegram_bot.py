#!/usr/bin/env python3
import html as html_lib
import json
import mysql.connector
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_CONFIG = os.path.join(BASE_DIR, "config.json")
CONFIG_FILE = LOCAL_CONFIG

# Load configuration
try:
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)
except Exception as e:
    print(f"[BOT ERROR] Unable to load {CONFIG_FILE}: {e}")
    sys.exit(1)

DB_CONFIG = config["db"]
TELEGRAM_CFG = config.get("telegram", {})
TOKEN = TELEGRAM_CFG.get("token", "")

# Flexible extraction of admin IDs (supports single int/str or list in config.json)
raw_admins = TELEGRAM_CFG.get("admin_ids", [])
if not isinstance(raw_admins, list):
    raw_admins = [raw_admins]

ADMIN_IDS = set()
for item in raw_admins:
    if isinstance(item, str) and "," in item:
        for sub in item.split(","):
            try:
                ADMIN_IDS.add(int(sub.strip()))
            except ValueError:
                pass
    else:
        try:
            ADMIN_IDS.add(int(item))
        except (ValueError, TypeError):
            pass

if not TOKEN or TOKEN == "YOUR_TELEGRAM_BOT_TOKEN":
    print("[BOT WARNING] Telegram token not configured in config.json")

API_BASE = f"https://api.telegram.org/bot{TOKEN}"
WWW_PATH = config["www"]["path"]
PY_PATH = config["scripts"]["env"]
TICKER_FILE = os.path.join(WWW_PATH, "ticker.txt")
MSG_FILE = os.path.join(WWW_PATH, "message.txt")
BANNED_FILE = os.path.join(PY_PATH, "banned.json")
SOLTICK_SCRIPT = os.path.join(PY_PATH, "soltick.py")
LOCAL_API_URL = "http://127.0.0.1:8080"
MAX_TG_MSG_LEN = 3800

# Spider Node and App Info
CONNECTOR_CFG = config.get("connector", {})
SPIDER_HOST = CONNECTOR_CFG.get("host", "N/A")
SPIDER_PORT = CONNECTOR_CFG.get("port", "N/A")
SPIDER_CALL = CONNECTOR_CFG.get("call", "N/A")

APP_CFG = config.get("app", {})
APP_TITLE = APP_CFG.get("title", "DX Viewer")
APP_VERSION = APP_CFG.get("version", "1.6")
APP_CALL = APP_CFG.get("call", "DX-CLUSTER")


def is_admin(user_id):
    """Check whether the Telegram user belongs to the authorized Sysop group."""
    return user_id in ADMIN_IDS


def _split_message_chunks(text, max_len=MAX_TG_MSG_LEN):
    """Split message on newlines (\n) to respect the 4096-character limit without breaking HTML tags."""
    if len(text) <= max_len:
        return [text]

    chunks = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(line) > max_len:
            if current:
                chunks.append(current.rstrip("\n"))
                current = ""
            for i in range(0, len(line), max_len):
                chunks.append(line[i:i + max_len])
            continue

        if len(current) + len(line) > max_len:
            if current:
                chunks.append(current.rstrip("\n"))
            current = line
        else:
            current += line

    if current:
        chunks.append(current.rstrip("\n"))
    return chunks


def send_message(chat_id, text, parse_mode="HTML"):
    url = f"{API_BASE}/sendMessage"
    for chunk in _split_message_chunks(text):
        data = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": parse_mode
        }).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=data)
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception as e:
            print(f"[BOT ERROR] Failed to send message to {chat_id}: {e}")


def load_banned_list():
    if not os.path.exists(BANNED_FILE):
        return []
    try:
        with open(BANNED_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return sorted({str(c).strip().upper() for c in data if str(c).strip()})
    except Exception as e:
        print(f"[BOT ERROR] Failed to read {BANNED_FILE}: {e}")
    return []


def save_banned_list(banned_list):
    tmp_file = f"{BANNED_FILE}.tmp"
    clean_list = sorted({str(c).strip().upper() for c in banned_list if str(c).strip()})
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(clean_list, f, indent=2)
    os.replace(tmp_file, BANNED_FILE)


def trigger_soltick():
    """Invoke soltick.py synchronously to immediately rewrite ticker.txt."""
    try:
        if os.path.exists(SOLTICK_SCRIPT):
            res = subprocess.run(
                [sys.executable, SOLTICK_SCRIPT],
                capture_output=True,
                text=True,
                timeout=15
            )
            if res.returncode == 0:
                print("[BOT] soltick.py executed successfully.")
            else:
                print(f"[BOT ERROR] soltick.py returned an error: {res.stderr}")
        else:
            print(f"[BOT WARNING] Script not found at {SOLTICK_SCRIPT}")
    except Exception as e:
        print(f"[BOT ERROR] Unable to execute soltick.py: {e}")


def handle_solar(chat_id):
    if not os.path.exists(TICKER_FILE):
        send_message(
            chat_id,
            "⚠️ <b>Solar data unavailable</b> (ticker.txt missing)."
        )
        return

    try:
        with open(TICKER_FILE, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f.readlines() if l.strip()]

        solar_data = {}
        msg_text = ""

        for line in lines:
            if ":" in line:
                k, v = line.split(":", 1)
                k = k.strip().upper()
                v = v.strip()
                if k == "MSG":
                    msg_text = v
                else:
                    solar_data[k] = v

        html = "☀️ <b>DX Viewer - Solar &amp; Propagation Data</b>\n\n"
        if "UPDATED" in solar_data:
            html += f"🕒 <i>Updated: {html_lib.escape(solar_data['UPDATED'])}</i>\n"
        if "SOLARFLUX" in solar_data:
            html += f"📡 <b>Solar Flux (SFI):</b> {html_lib.escape(solar_data['SOLARFLUX'])}\n"
        if "SUNSPOTS" in solar_data:
            html += f"☀️ <b>Sunspots (SN):</b> {html_lib.escape(solar_data['SUNSPOTS'])}\n"
        if "SOLARWIND" in solar_data:
            html += f"💨 <b>Solar Wind:</b> {html_lib.escape(solar_data['SOLARWIND'])} km/s\n"

        for k, v in solar_data.items():
            if k.startswith("HF PROP"):
                html += f"\n📊 <b>{html_lib.escape(k)}:</b>\n<code>{html_lib.escape(v)}</code>\n"

        if msg_text:
            html += f"\n📢 <b>Active Notice:</b>\n<i>{html_lib.escape(msg_text)}</i>\n"

        send_message(chat_id, html)

    except Exception as e:
        send_message(
            chat_id, f"⚠️ Error reading solar information: {html_lib.escape(str(e))}"
        )


def handle_dx(chat_id, query_str):
    query_str = query_str.strip()
    if not query_str:
        send_message(
            chat_id,
            "⚠️ Please specify a callsign or prefix.\nExample: <code>/dx 3D2</code> or <code>/dx W1AW</code>"
        )
        return

    url = f"{LOCAL_API_URL}/api/search?dx={urllib.parse.quote(query_str)}&limit=10"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        if not data:
            send_message(
                chat_id,
                f"🔍 No recent spots found for: <b>{html_lib.escape(query_str)}</b>"
            )
            return

        html = f"📻 <b>Latest spots for '{html_lib.escape(query_str)}':</b>\n\n"
        for s in data:
            dx = html_lib.escape(str(s.get("dx_call", "N/A")))
            freq = html_lib.escape(str(s.get("frequency", "N/A")))
            spotter = html_lib.escape(str(s.get("spotter", "N/A")))
            band = html_lib.escape(str(s.get("band", "")))
            mode = html_lib.escape(str(s.get("mode", "")))
            st = html_lib.escape(str(s.get("spot_time", "")))
            comm = html_lib.escape(str(s.get("comment", "")))

            info_bm = f"[{band}/{mode}]" if band or mode else ""
            html += f"• <b>{dx}</b> on <code>{freq} kHz</code> {info_bm} de <b>{spotter}</b> [{st}]\n"
            if comm:
                html += f"  <i>Notes: {comm}</i>\n"

        send_message(chat_id, html)

    except Exception as e:
        send_message(
            chat_id, f"⚠️ Unable to reach local API: {html_lib.escape(str(e))}"
        )


def handle_users(chat_id):
    url = f"{LOCAL_API_URL}/api/users"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=10) as resp:
            users = json.loads(resp.read().decode("utf-8"))

        if not users:
            send_message(
                chat_id, "ℹ️ No users currently connected to the cluster."
            )
            return

        html = f"👥 <b>Connected Cluster Users/Nodes ({len(users)}):</b>\n\n"
        for u in users:
            call = html_lib.escape(str(u.get("call", "-")))
            utype = html_lib.escape(str(u.get("type", "-")))
            state = html_lib.escape(str(u.get("state", "-")))
            name = html_lib.escape(str(u.get("name", "-")))
            html += f"• <b>{call}</b> ({utype}) - {state} | {name}\n"

        send_message(chat_id, html)

    except Exception as e:
        send_message(
            chat_id, f"⚠️ Error retrieving connected users: {html_lib.escape(str(e))}"
        )


def handle_statc(chat_id):
    url = f"{LOCAL_API_URL}/api/stats"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        count = data.get("monthly_unique_users", 0)
        month = data.get("month", "")
        period = f" ({html_lib.escape(month)})" if month else ""

        html = (
            f"📊 <b>Web Access Statistics</b>\n\n"
            f"Since the start of the month{period}, <b>{count}</b> unique users have connected."
        )
        send_message(chat_id, html)

    except Exception as e:
        send_message(
            chat_id, f"⚠️ Error retrieving statistics: {html_lib.escape(str(e))}"
        )


def handle_pending(chat_id, user_id):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT callsign, DATE_FORMAT(created_at, '%Y-%m-%d %H:%i') AS created_at
            FROM users
            WHERE status = 'pending'
            ORDER BY created_at ASC
            """
        )
        rows = cursor.fetchall()
        cursor.close()
        conn.close()

        if not rows:
            send_message(chat_id, "✅ No pending registration requests.")
            return

        html = f"⏳ <b>Registrations pending approval ({len(rows)}):</b>\n\n"
        for r in rows:
            c = html_lib.escape(r["callsign"])
            dt = html_lib.escape(str(r["created_at"]))
            html += f"• <b>{c}</b> (requested on {dt})\n  ↳ <code>/approve {c}</code>  |  <code>/reject {c}</code>\n"

        send_message(chat_id, html)
    except Exception as e:
        send_message(chat_id, f"⚠️ Error reading users database: {html_lib.escape(str(e))}")


def handle_approve(chat_id, user_id, text_args):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    call = text_args.strip().split()[0].upper() if text_args.strip() else ""
    if not call:
        send_message(
            chat_id,
            "⚠️ Please specify the callsign to approve.\nExample: <code>/approve IU4XXX</code>"
        )
        return

    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT status FROM users WHERE callsign = %s LIMIT 1", (call,))
        row = cursor.fetchone()

        if not row:
            cursor.close()
            conn.close()
            send_message(chat_id, f"🔍 Callsign <b>{html_lib.escape(call)}</b> not found.")
            return

        if row["status"] == "approved":
            cursor.close()
            conn.close()
            send_message(chat_id, f"ℹ️ User <b>{html_lib.escape(call)}</b> is already approved.")
            return

        cursor.execute(
            "UPDATE users SET status = 'approved', approved_at = NOW() WHERE callsign = %s",
            (call,)
        )
        conn.commit()
        cursor.close()
        conn.close()

        send_message(
            chat_id,
            f"✅ <b>User enabled:</b> <code>{html_lib.escape(call)}</code>\n"
            f"They can now log in on the website and send spots."
        )
    except Exception as e:
        send_message(chat_id, f"⚠️ Error during approval: {html_lib.escape(str(e))}")


def handle_reject(chat_id, user_id, text_args):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    call = text_args.strip().split()[0].upper() if text_args.strip() else ""
    if not call:
        send_message(
            chat_id,
            "⚠️ Please specify the callsign to reject.\nExample: <code>/reject IU4XXX</code>"
        )
        return

    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT status FROM users WHERE callsign = %s LIMIT 1", (call,))
        row = cursor.fetchone()

        if not row:
            cursor.close()
            conn.close()
            send_message(chat_id, f"🔍 Callsign <b>{html_lib.escape(call)}</b> not found.")
            return

        cursor.execute("DELETE FROM user_sessions WHERE callsign = %s", (call,))
        cursor.execute("UPDATE users SET status = 'rejected' WHERE callsign = %s", (call,))
        conn.commit()
        cursor.close()
        conn.close()

        send_message(
            chat_id,
            f"🚫 <b>Request rejected / user disabled:</b> <code>{html_lib.escape(call)}</code>"
        )
    except Exception as e:
        send_message(chat_id, f"⚠️ Error during rejection: {html_lib.escape(str(e))}")


def handle_ban(chat_id, user_id, text_args):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    call = text_args.strip().split()[0].upper().rstrip("*") if text_args.strip() else ""
    if not call:
        send_message(
            chat_id,
            "⚠️ Please specify the callsign to ban.\nExample: <code>/ban SPAM1</code>"
        )
        return

    try:
        banned = load_banned_list()
        if call in banned:
            send_message(chat_id, f"ℹ️ Callsign <b>{html_lib.escape(call)}</b> is already on the banned list.")
            return

        banned.append(call)
        save_banned_list(banned)
        safe_call = html_lib.escape(call)
        send_message(
            chat_id,
            f"🚫 <b>Spotter banned:</b> <code>{safe_call}</code>\n"
            f"Spots from <code>{safe_call}</code> (and <code>{safe_call}/*</code> variants) will be dropped."
        )
    except Exception as e:
        send_message(chat_id, f"⚠️ Error updating banned.json: {html_lib.escape(str(e))}")


def handle_unban(chat_id, user_id, text_args):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    call = text_args.strip().split()[0].upper().rstrip("*") if text_args.strip() else ""
    if not call:
        send_message(
            chat_id,
            "⚠️ Please specify the callsign to unban.\nExample: <code>/unban SPAM1</code>"
        )
        return

    try:
        banned = load_banned_list()
        if call not in banned:
            send_message(chat_id, f"ℹ️ Callsign <b>{html_lib.escape(call)}</b> is not on the banned list.")
            return

        banned = [c for c in banned if c != call]
        save_banned_list(banned)
        send_message(
            chat_id,
            f"✅ <b>Spotter unbanned:</b> <code>{html_lib.escape(call)}</code>"
        )
    except Exception as e:
        send_message(chat_id, f"⚠️ Error updating banned.json: {html_lib.escape(str(e))}")


def handle_banlist(chat_id, user_id):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    banned = load_banned_list()
    if not banned:
        send_message(chat_id, "ℹ️ No spotters are currently banned.")
        return

    html = f"🚫 <b>Banned Spotters ({len(banned)}):</b>\n\n"
    for c in banned:
        html += f"• <code>{html_lib.escape(c)}</code>\n"
    send_message(chat_id, html)


def handle_broadcast(chat_id, user_id, text_args):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    parts = text_args.strip().split(maxsplit=1)
    if not parts:
        send_message(
            chat_id,
            "⚠️ Invalid syntax.\nUsage: <code>/broadcast &lt;TTL_hours&gt; &lt;message&gt;</code>\nExample: <code>/broadcast 6 40m contest tonight!</code> (Use 0 for infinite)"
        )
        return

    try:
        ttl = float(parts[0])
        msg_content = parts[1] if len(parts) > 1 else ""
    except ValueError:
        ttl = 0.0
        msg_content = text_args.strip()

    if not msg_content:
        send_message(
            chat_id, "⚠️ Message text cannot be empty."
        )
        return

    content = f"TTL: {ttl}\n{msg_content}\n"
    try:
        with open(MSG_FILE, "w", encoding="utf-8") as f:
            f.write(content)

        trigger_soltick()

        send_message(
            chat_id,
            f"✅ <b>Message saved and ticker updated!</b>\nTTL: {ttl}h\nText: <i>{html_lib.escape(msg_content)}</i>"
        )
    except Exception as e:
        send_message(
            chat_id, f"⚠️ Error writing message.txt: {html_lib.escape(str(e))}"
        )


def handle_clearticker(chat_id, user_id):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    if os.path.exists(MSG_FILE):
        try:
            os.remove(MSG_FILE)
            trigger_soltick()
            send_message(
                chat_id, "🧹 <b>Notice removed and ticker updated.</b> <code>message.txt</code> deleted."
            )
        except Exception as e:
            send_message(chat_id, f"⚠️ Error removing notice: {html_lib.escape(str(e))}")
    else:
        send_message(chat_id, "ℹ️ No active notice to remove.")


def handle_status(chat_id, user_id):
    if not is_admin(user_id):
        send_message(
            chat_id, "⛔ <i>Command reserved for administrators (Sysop).</i>"
        )
        return

    api_status = "❌ OFFLINE"
    try:
        req = urllib.request.Request(f"{LOCAL_API_URL}/api/search?limit=1")
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.status == 200:
                api_status = "✅ ONLINE"
    except Exception:
        pass

    pending_count = "?"
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM users WHERE status = 'pending'")
        pending_count = cursor.fetchone()[0]
        cursor.close()
        conn.close()
    except Exception:
        pass

    ticker_exists = "✅ Present" if os.path.exists(TICKER_FILE) else "❌ Missing"
    msg_exists = "📢 Active" if os.path.exists(MSG_FILE) else "⚪ None"

    spots_file = os.path.join(WWW_PATH, "spots.json")
    spots_status = "✅ Present" if os.path.exists(spots_file) else "❌ Missing"
    banned_count = len(load_banned_list())

    html = f"🖥️ <b>DX Viewer System Health Status</b>\n\n"
    html += f"• <b>API Server (port 8080):</b> {api_status}\n"
    html += f"• <b>Ticker File (ticker.txt):</b> {ticker_exists}\n"
    html += f"• <b>Spots File (spots.json):</b> {spots_status}\n"
    html += f"• <b>Active Notices (message.txt):</b> {msg_exists}\n"
    html += f"• <b>Banned Spotters (banned.json):</b> {banned_count}\n"
    html += f"• <b>Pending registrations:</b> {pending_count}\n"
    html += f"• <b>Connected Spider Node:</b> <code>{html_lib.escape(str(SPIDER_HOST))}:{html_lib.escape(str(SPIDER_PORT))}</code> ({html_lib.escape(str(SPIDER_CALL))})\n"

    send_message(chat_id, html)


def handle_info(chat_id):
    html = f"ℹ️ <b>DX Viewer System Info</b>\n\n"
    html += f"• <b>Application:</b> {html_lib.escape(str(APP_TITLE))} v{html_lib.escape(str(APP_VERSION))}\n"
    html += f"• <b>Sysop / Station:</b> {html_lib.escape(str(APP_CALL))}\n"
    html += f"• <b>Spider Cluster:</b> <code>{html_lib.escape(str(SPIDER_HOST))}:{html_lib.escape(str(SPIDER_PORT))}</code> (Login: {html_lib.escape(str(SPIDER_CALL))})\n"
    html += f"• <b>Author &amp; Development:</b> IU4QTF\n"
    html += f"• <b>Year:</b> 2026\n"
    html += f"• <b>License:</b> Open Source / GNU GPLv3\n"
    send_message(chat_id, html)


def handle_help(chat_id, user_id):
    html = "🤖 <b>DX Viewer Bot - Help Menu</b>\n"
    html += f"🔌 <i>Connected Spider Node: <code>{html_lib.escape(str(SPIDER_HOST))}:{html_lib.escape(str(SPIDER_PORT))}</code></i>\n\n"
    html += "<b>User Commands:</b>\n"
    html += "• /solar - Show solar indices and HF propagation\n"
    html += "• /dx &lt;call/prefix&gt; - Search recent spots (e.g. /dx 3D2 or /dx W1AW)\n"
    html += "• /users - List stations connected to the cluster\n"
    html += "• /statc - Unique users connected since the start of the month\n"
    html += "• /info - System information, author, and version\n"
    html += "• /help - Show this help message\n\n"

    if is_admin(user_id):
        html += "<b>Sysop Commands:</b>\n"
        html += "• /pending - List web registrations pending approval\n"
        html += "• /approve &lt;call&gt; - Approve a registered web user\n"
        html += "• /reject &lt;call&gt; - Reject or disable a web user\n"
        html += "• /ban &lt;call&gt; - Ban a spotter (e.g. /ban SPAM1)\n"
        html += "• /unban &lt;call&gt; - Unban a spotter\n"
        html += "• /banlist - List banned spotters\n"
        html += "• /broadcast &lt;TTL&gt; &lt;msg&gt; - Set ticker notice (TTL 0 = infinite)\n"
        html += "• /clearticker - Remove the active ticker notice\n"
        html += "• /status - System health checks\n"

    send_message(chat_id, html)


def process_update(update):
    if "message" not in update:
        return

    msg = update["message"]
    chat_id = msg.get("chat", {}).get("id")
    user_id = msg.get("from", {}).get("id")
    text = msg.get("text", "").strip()

    if not text or not chat_id:
        return

    cmd_parts = text.split(maxsplit=1)
    cmd = cmd_parts[0].lower()
    args = cmd_parts[1] if len(cmd_parts) > 1 else ""

    if "@" in cmd:
        cmd = cmd.split("@")[0]

    if cmd in ["/solar", "/prop"]:
        handle_solar(chat_id)
    elif cmd == "/dx":
        handle_dx(chat_id, args)
    elif cmd in ["/users", "/who"]:
        handle_users(chat_id)
    elif cmd == "/statc":
        handle_statc(chat_id)
    elif cmd == "/pending":
        handle_pending(chat_id, user_id)
    elif cmd == "/approve":
        handle_approve(chat_id, user_id, args)
    elif cmd == "/reject":
        handle_reject(chat_id, user_id, args)
    elif cmd == "/ban":
        handle_ban(chat_id, user_id, args)
    elif cmd == "/unban":
        handle_unban(chat_id, user_id, args)
    elif cmd == "/banlist":
        handle_banlist(chat_id, user_id)
    elif cmd in ["/info", "/about"]:
        handle_info(chat_id)
    elif cmd == "/broadcast":
        handle_broadcast(chat_id, user_id, args)
    elif cmd in ["/clearticker", "/clearnews"]:
        handle_clearticker(chat_id, user_id)
    elif cmd == "/status":
        handle_status(chat_id, user_id)
    elif cmd in ["/start", "/help"]:
        handle_help(chat_id, user_id)


def main():
    print(f"[BOT v1.6] DX Viewer Telegram Bot started for {len(ADMIN_IDS)} admin(s).")
    offset = 0

    while True:
        try:
            url = f"{API_BASE}/getUpdates?offset={offset}&timeout=20"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=25) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                if res.get("ok"):
                    for update in res.get("result", []):
                        offset = update["update_id"] + 1
                        process_update(update)
        except Exception as e:
            print(f"[BOT LOOP ERROR] {e}")
            time.sleep(5)


if __name__ == "__main__":
    main()
