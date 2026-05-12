"""
config.py — Load and validate bot configuration from config.json
Edit config.json to change any filter without touching code.
"""

import json
import os
import sys

CONFIG_FILE = os.path.join(os.path.dirname(__file__), "config.json")

DEFAULTS = {
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "min_ath_threshold": 10000,        # ATH must be at least $10k
    "max_ath_threshold": 350000,       # ATH must be no more than $350k
    "dip_pct_required": 50,            # Token must dip at least 50% from ATH
    "ath_window_hours": 24,            # ATH must be captured within first 24 hours
    "poll_interval_seconds": 60,
    "token_poll_delay_seconds": 0.5,
    "tokens_per_poll": 200,
    "db_path": "pump_ath.db",
}


def load_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        # Write default config so user can fill in tokens
        with open(CONFIG_FILE, "w") as f:
            json.dump(DEFAULTS, f, indent=2)
        print(f"[config] Created default config.json — please fill in your Telegram credentials.")
        sys.exit(0)

    with open(CONFIG_FILE) as f:
        cfg = json.load(f)

    # Merge with defaults for any missing keys
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)

    # Validate required fields
    if not cfg["telegram_bot_token"]:
        print("[config] ERROR: telegram_bot_token is empty. Edit config.json.")
        sys.exit(1)
    if not cfg["telegram_chat_id"]:
        print("[config] ERROR: telegram_chat_id is empty. Edit config.json.")
        sys.exit(1)

    return cfg