# pump.fun ATH Reclaim Alert Bot

Monitors every pump.fun token from launch. Fires a Telegram alert the moment a
token reclaims its All-Time-High marketcap after having dipped ≥50% from it.

---

## How It Works

1. Token Discovery — Polls pump.fun's public API every 60 s for the latest tokens.
2. ATH Tracking — Records the highest marketcap seen for every token from first observation.
3. Dip Detection — Once a token drops ≥50% below its ATH, it enters "watch for reclaim" mode.
4. Alert — The moment it crosses back above its ATH, a Telegram message fires instantly.
5. Repeat — After an alert, the cycle resets. Multiple reclaims = multiple alerts. ✅

---

## Telegram Alert Example

```
🚀 ATH RECLAIM ALERT (#2)

$Burnie (Burnie Token)
━━━━━━━━━━━━━━━━━━
🏆 ATH:         $1,000,000
📉 Dip Low:     $340,000  (-66.0%)
📈 Current MC:  $1,050,000
━━━━━━━━━━━━━━━━━━
🔗 View on pump.fun
```

---

## Quick Setup (VPS — Ubuntu 22.04)

### 1. Upload the bot files

```bash
scp -r pump_alert_bot/ root@YOUR_VPS_IP:/opt/pump_alert_bot
```

### 2. Install Python & dependencies

```bash
cd /opt/pump_alert_bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Create your Telegram bot

1. Open Telegram → search **@BotFather** → `/newbot`
2. Copy the **bot token** it gives you.
3. Start a chat with your new bot, then visit:
   `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`
   — send any message to the bot first, then read `"chat":{"id":...}` from the JSON.
4. Copy that number as your **chat_id**.

### 4. Edit config.json

```json
{
  "telegram_bot_token": "123456:ABC-your-token",
  "telegram_chat_id": "987654321",

  "min_ath_threshold": 50000,
  "dip_pct_required": 50,

  "poll_interval_seconds": 60,
  "token_poll_delay_seconds": 0.5,
  "tokens_per_poll": 200,

  "db_path": "pump_ath.db"
}
```

### 5. Run manually to test

```bash
source venv/bin/activate
python monitor.py
```

You should see log lines like:

```
[INFO] Telegram bot connected: @YourBotName
[INFO] 🟢 Monitoring started | ATH min: $50,000 | Dip required: 50% | Poll: 60s
[INFO] Fetched 200 tokens from pump.fun
```

### 6. Install as a system service (runs 24/7, auto-restarts)

```bash
cp pump-alert.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable pump-alert
systemctl start pump-alert
systemctl status pump-alert   # confirm it's running
```

View live logs:

```bash
journalctl -u pump-alert -f
```

---

## Changing Filters (No Coding Required)

Open `config.json` with any text editor and change the values, then restart:

| Setting                 | What It Does                                     | Example          |
| ----------------------- | ------------------------------------------------ | ---------------- |
| `min_ath_threshold`     | Only alert if token's ATH was at least this USD  | `100000` = $100k |
| `dip_pct_required`      | How far below ATH before reclaim tracking starts | `50` = 50% dip   |
| `poll_interval_seconds` | How often to scan for new tokens                 | `30` = every 30s |
| `tokens_per_poll`       | How many tokens to check per cycle               | `200`            |

After editing, restart the service:

```bash
systemctl restart pump-alert
```

---

## API Costs

**$0.** The bot uses:

- `pump.fun` public frontend API — free, no key needed
- SQLite — local file, free
- Telegram Bot API — free

Your only cost is the VPS: **~$4–7/month** (DigitalOcean, Hetzner, Vultr).

---

## File Structure

```
pump_alert_bot/
├── monitor.py          # Main monitoring loop
├── config.py           # Config loader
├── config.json         # ← Edit this to change all settings
├── requirements.txt    # Python dependencies
├── pump-alert.service  # systemd unit (VPS auto-start)
├── pump_ath.db         # SQLite database (auto-created)
└── bot.log             # Log file (auto-created)
```

---

## Troubleshooting

**No alerts firing?**

- Make sure you've started a chat with your bot in Telegram first.
- Verify `telegram_chat_id` is correct (use `/getUpdates` method above).
- Lower `min_ath_threshold` temporarily to test.

**Bot stops after VPS reboot?**

- Make sure you ran `systemctl enable pump-alert` — this makes it start on boot.

**Rate limiting from pump.fun?**

- Increase `token_poll_delay_seconds` to `1.0` or `2.0`.
