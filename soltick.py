#!/usr/bin/env python3
import datetime
import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

try:
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)
except Exception as e:
    print(f"[SOLTICK ERROR] Unable to load {CONFIG_FILE}: {e}")
    sys.exit(1)

www_path = cfg["www"]["path"]

OUT_FILE = os.path.join(www_path, "ticker.txt")
MSG_FILE = os.path.join(www_path, "message.txt")
URL = "https://www.mapforham.com/hf-propagation/data/solar.xml"

# 1. Fetch solar XML data
req = urllib.request.Request(
    URL,
    headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    },
)

lines = []
success = False
err_msg = ""

try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        xml_bytes = resp.read()

    root = ET.fromstring(xml_bytes)
    solardata = root.find("solardata")
    if solardata is None:
        solardata = root if root.tag == "solardata" else None

    if solardata is None:
        raise ValueError("Node <solardata> not found in XML structure.")

    for tag in ["updated", "solarflux", "sunspots", "solarwind"]:
        node = solardata.find(tag)
        val = node.text.strip() if node is not None and node.text else "N/A"
        lines.append(f"{tag.upper()}: {val}\n")

    # HF conditions filtered by UTC time slot (day / night)
    now_utc_hour = datetime.datetime.now(datetime.timezone.utc).hour
    current_time_slot = "day" if 6 <= now_utc_hour < 18 else "night"

    calc_cond = solardata.find("calculatedconditions")
    if calc_cond is not None:
        hf_status = []
        for band in calc_cond.findall("band"):
            name = band.get("name")
            b_time = band.get("time")
            status = band.text.strip() if band.text else "N/A"

            if b_time == current_time_slot:
                hf_status.append(f"{name}: {status}")

        if hf_status:
            lines.append(
                f"HF PROP ({current_time_slot.upper()}): "
                + " | ".join(hf_status)
                + "\n"
            )

    success = True

except Exception as e:
    err_msg = str(e)
    lines = [f"ERR: {err_msg}\n"]
    success = False

# 2. Check and process message.txt (Announcements and Extra Ticker)
if os.path.exists(MSG_FILE):
    try:
        with open(MSG_FILE, "r", encoding="utf-8") as mf:
            raw_content = mf.read().strip()

        if raw_content:
            msg_lines = raw_content.splitlines()
            ttl_hours = 0.0
            message_body_lines = []

            # Check for TTL header on the first line
            first_line = msg_lines[0].strip()
            if first_line.upper().startswith("TTL:"):
                try:
                    ttl_hours = float(first_line.split(":", 1)[1].strip())
                    message_body_lines = msg_lines[1:]
                except ValueError:
                    ttl_hours = 0.0
                    message_body_lines = msg_lines
            else:
                ttl_hours = 0.0
                message_body_lines = msg_lines

            message_text = " ".join(
                line.strip() for line in message_body_lines if line.strip()
            )

            # Calculate file age in hours
            file_age_hours = (time.time() - os.path.getmtime(MSG_FILE)) / 3600.0

            # If TTL > 0 and expired, remove the file and do not append
            if ttl_hours > 0 and file_age_hours >= ttl_hours:
                os.remove(MSG_FILE)
                print(
                    f"[SOLTICK] Message expired ({file_age_hours:.1f}h >= {ttl_hours}h). message.txt removed."
                )
            else:
                # Message is still valid or has TTL: 0 (persistent)
                if message_text:
                    lines.append(f"MSG: {message_text}\n")
                    print(
                        f"[SOLTICK] Message appended (TTL: {ttl_hours}h, Age: {file_age_hours:.1f}h)"
                    )
    except Exception as me:
        print(f"[SOLTICK ERROR] Unable to read message.txt: {me}")

# 3. Final write to ticker.txt
try:
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.writelines(lines)
    if success:
        print(f"[SOLTICK] Data successfully written to {OUT_FILE}")
    else:
        print(f"[SOLTICK] Propagation error logged to {OUT_FILE}: {err_msg}")
except Exception as fe:
    print(f"[SOLTICK CRITICAL ERROR] Write failed on {OUT_FILE}: {fe}")
