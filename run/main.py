#!/usr/bin/env python3
# main.py

import asyncio
import threading
import time
import os 
from flask import Flask, jsonify, render_template
from redis import Redis
from telethon import TelegramClient, events
from telethon.sessions import StringSession

# Your custom logic imports
from utils.config_loader import APP_CONFIG
from utils.vault import Vault
from claw_robot import OpenClawRobot
import logging
import backtest
import request

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    force=True,          # override any earlier config
)
logger = logging.getLogger("avangarde.main")
# 1. Initialization & Config
REDIS_HOST = Vault.get("REDIS_HOST", "127.0.0.1") if hasattr(Vault, 'get') else "localhost" # Fallback if Vault isn't fully configured for host yet
TG_API_ID = int(Vault.get("TG_ID"))
TG_API_HASH = Vault.get("TG_HASH")
TG_SESSION_STR = Vault.get("TG_SESSION")

# Persistent Connections
r = Redis(host=REDIS_HOST, port=6379, decode_responses=True)

# Initialize the Brain/Orchestrator
robot = OpenClawRobot(APP_CONFIG, r)

# Initialize Telegram
client = TelegramClient(StringSession(TG_SESSION_STR), TG_API_ID, TG_API_HASH)

app = Flask(__name__, 
            template_folder='web/templates', 
            static_folder='web/static')

# --- TELEGRAM INGESTOR LOGIC ---

@client.on(events.NewMessage)
async def handle_new_message(event):
    """Core Ingestion: Dump to Redis instantly. DO NOT process here."""
    try:
        raw_text = event.raw_text
        # Push to the queue that the Lua script in claw_robot is watching
        r.lpush("breaking_news", raw_text)
        print(f"📥 Ingested new message to queue.")
    except Exception as e:
        print(f"❌ Ingestion Error: {e}")

# --- WEB ROUTES (Flask) ---

@app.route('/')
def dashboard():
    snipes = r.get("total_trades") or 0
    return render_template('dashboard.html', 
                           snipes=snipes, 
                           app_name=APP_CONFIG['app']['name'])

@app.route('/health')
def health():
    try:
        redis_ok = r.ping()
    except:
        redis_ok = False
    return jsonify({
        "status": "running", 
        "redis_connected": redis_ok,
        "primary_llm": APP_CONFIG['llm']['primary'],
        "queue_depth": r.llen("breaking_news") # Add queue monitoring
    }), 200

@app.route('/test-dump')
def test_dump():
    """Quick check that breaking_news_archive has data."""
    try:
        events = backtest.dump_archive(r, hours=168)  # last 7 days
        return jsonify({
            "status": "ok",
            "count": len(events),
            "sample": events[:3] if events else [],
            "oldest": events[0]["ts"] if events else None,
            "newest": events[-1]["ts"] if events else None,
        })
    except Exception as e:
        return jsonify({"status": "error", "msg": str(e)}), 500

@app.route('/backtest', methods=['POST'])
def run_backtest_endpoint():
    data = request.get_json(force=True)
    ohlc_path = data["ohlc_path"]
    events_path = data.get("events_path")          # optional
    hours = int(data.get("hours", 168))             # how far back to dump

    if events_path:
        result = backtest.run(
            ohlc_path=ohlc_path,
            events_path=events_path,
            decide_fn=robot.decide_from_event,
            initial_cash=float(data.get("cash", 10000)),
            lookahead=int(data.get("lookahead", 1)),
        )
    else:
        # no file → dump from Redis archive
        events = backtest.dump_archive(r, hours=hours)
        result = backtest.run(
            ohlc_path=ohlc_path,
            events=events,
            decide_fn=robot.decide_from_event,
            initial_cash=float(data.get("cash", 10000)),
            lookahead=int(data.get("lookahead", 1)),
        )

    return jsonify(result)
  
@app.route("/train-scorer", methods=["POST"])
def train_scorer_route():
    try:
        data = request.get_json(silent=True) or {}
        ohlc_path = data.get("ohlc_path")

        if not ohlc_path:
            return jsonify({
                "status": "error",
                "msg": "ohlc_path required in JSON body"
            }), 400

        events = backtest.dump_archive(r, hours=24 * 30)
        if not events:
            return jsonify({"status": "error", "msg": "no events in archive"}), 400

        ohlc = backtest.load_ohlc(ohlc_path)
        if ohlc is None or ohlc.empty:
            return jsonify({
                "status": "error",
                "msg": f"failed to load OHLC from {ohlc_path}"
            }), 400

        result = backtest.train_scorer(events, ohlc, APP_CONFIG)
        return jsonify({"status": "ok", **result}), 200

    except FileNotFoundError as e:
        return jsonify({"status": "error", "msg": f"file not found: {e}"}), 400
    except Exception as e:
        logger.exception("train-scorer failed")
        return jsonify({"status": "error", "msg": str(e)}), 500

# --- CONCURRENCY MANAGEMENT ---

def run_flask():
    port = int(os.getenv("PORT", "80"))
    print(f"🌐 Flask listening on 0.0.0.0:{port}")
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


def run_robot():
    print("🤖 Claw Robot Core Online.")
    while True:
        try:
            robot.tick()
        except Exception as e:
            print(f"⚠️ Robot Loop Error: {e}")
        time.sleep(0.01)
  
async def run_telegram():
    print(f"🚀 Starting {APP_CONFIG['app']['name']} Ingestor...")
    await client.start()
    print("✅ Telegram Client Online & Listening.")
    await client.run_until_disconnected()

if __name__ == "__main__":
    mode = (os.getenv("MODE") or "all").strip().lower()
    print(f"MODE={mode}", flush=True)

    if mode == "api":
        print("role=api flask_only", flush=True)
        run_flask()

    elif mode == "agent":
        print("role=agent robot+telegram no_flask", flush=True)
        robot_thread = threading.Thread(target=run_robot, daemon=True)
        robot_thread.start()
        try:
            asyncio.run(run_telegram())
        except KeyboardInterrupt:
            print("🛑 Shutting down...")

    else:
        print("role=all (legacy combined)", flush=True)
        flask_thread = threading.Thread(target=run_flask, daemon=True)
        flask_thread.start()
        robot_thread = threading.Thread(target=run_robot, daemon=True)
        robot_thread.start()
        try:
            asyncio.run(run_telegram())
        except KeyboardInterrupt:
            print("🛑 Shutting down...")
