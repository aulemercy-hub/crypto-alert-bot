"""
pump.fun ATH Reclaim Alert Bot
Monitors all pump.fun tokens from launch, tracks ATH per token,
and alerts via Telegram when a token reclaims ATH after a 50%+ dip.

Rules:
  - ATH must be between $10k and $350k
  - ATH must be set within the first 24 hours of token launch
  - Token must then dip at least 50% from that ATH
  - Alert fires only AFTER the 24-hour window has passed
  - Mayhem tokens are ignored

Data sources (all FREE, no API key needed):
  - PumpPortal WebSocket  -> new token discovery + mayhem detection
  - pump.fun frontend-api-v3 -> live marketcap per token
  - DexScreener API       -> marketcap fallback
"""

import asyncio
import aiohttp
import sqlite3
import logging
import json
import websockets
import datetime as dt
from telegram import Bot
from telegram.error import TelegramError
from config import load_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log"),
    ]
)
log = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# Database setup
# ─────────────────────────────────────────────
def init_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tokens (
            mint              TEXT PRIMARY KEY,
            name              TEXT,
            symbol            TEXT,
            first_seen        INTEGER,
            ath_mc            REAL DEFAULT 0,
            ath_time          INTEGER,
            ath_window_closed INTEGER DEFAULT 0,  -- 1 once 24h from launch has passed
            dip_low           REAL,
            dipped_50pct      INTEGER DEFAULT 0,
            alerted_count     INTEGER DEFAULT 0,
            last_alert        INTEGER
        );
        CREATE TABLE IF NOT EXISTS alert_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            mint       TEXT,
            symbol     TEXT,
            ath_mc     REAL,
            current_mc REAL,
            alerted_at INTEGER
        );
    """)
    conn.commit()
    return conn


# ─────────────────────────────────────────────
# Marketcap fetching (with fallback chain)
# ─────────────────────────────────────────────
PUMPFUN_V3_URL   = "https://frontend-api-v3.pump.fun/coins/{mint}"
DEXSCREENER_URL  = "https://api.dexscreener.com/latest/dex/tokens/{mint}"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Origin": "https://pump.fun",
    "Referer": "https://pump.fun/",
}

async def fetch_marketcap(session: aiohttp.ClientSession, mint: str) -> float:
    """Try pump.fun v3 first, fall back to DexScreener."""

    # ── Attempt 1: pump.fun v3 ──
    try:
        url = PUMPFUN_V3_URL.format(mint=mint)
        async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status == 200:
                data = await r.json()
                for key in ("market_cap", "usd_market_cap", "marketCap"):
                    val = data.get(key)
                    if val:
                        return float(val)
    except Exception as e:
        log.debug(f"v3 fetch failed for {mint[:8]}: {e}")

    # ── Attempt 2: DexScreener (free, no key) ──
    try:
        url = DEXSCREENER_URL.format(mint=mint)
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status == 200:
                data = await r.json()
                pairs = data.get("pairs") or []
                if pairs:
                    mc = pairs[0].get("marketCap") or pairs[0].get("fdv")
                    if mc:
                        return float(mc)
    except Exception as e:
        log.debug(f"DexScreener fetch failed for {mint[:8]}: {e}")

    return 0.0


# ─────────────────────────────────────────────
# Alert logic
# ─────────────────────────────────────────────
async def send_alert(bot: Bot, chat_id: str, token: sqlite3.Row, current_mc: float):
    symbol = token["symbol"] or "???"
    name   = token["name"]   or "Unknown"
    mint   = token["mint"]
    ath    = token["ath_mc"]
    dip    = token["dip_low"]
    count  = token["alerted_count"] + 1

    dip_pct = ((ath - dip) / ath * 100) if ath > 0 else 0

    msg = (
        f"🚀 *ATH RECLAIM ALERT* (#{count})\n\n"
        f"*{name}* (${symbol})\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🏆 ATH:         ${ath:,.0f}\n"
        f"📉 Dip Low:     ${dip:,.0f}  (-{dip_pct:.1f}%)\n"
        f"📈 Current MC:  ${current_mc:,.0f}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🔗 [View on pump.fun](https://pump.fun/{mint})\n"
        f"`{mint}`"
    )
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=msg,
            parse_mode="Markdown",
            disable_web_page_preview=False,
        )
        log.info(f"✅ Alert sent: {symbol} | ATH ${ath:,.0f} → dip ${dip:,.0f} → now ${current_mc:,.0f}")
    except TelegramError as e:
        log.error(f"Telegram send error: {e}")


MAYHEM_SUPPLY = 1_000_000_000_000_000  # 1 quadrillion raw units = mayhem mode marker
ATH_WINDOW_SECONDS = 24 * 3600         # 24 hours

def is_mayhem_token(token_data: dict) -> bool:
    """
    Mayhem tokens are identified by an initial_buy of exactly 0 SOL
    and a total_supply of 1,000,000,000,000,000 (1 quadrillion).
    PumpPortal includes these fields in the WebSocket payload.
    """
    supply = token_data.get("totalSupply") or token_data.get("total_supply") or 0
    try:
        if int(supply) == MAYHEM_SUPPLY:
            return True
    except (ValueError, TypeError):
        pass
    # Secondary check: market_cap field present and flagged
    if token_data.get("is_mayhem") or token_data.get("mayhem"):
        return True
    return False


# ─────────────────────────────────────────────
# Core ATH / dip logic
# ─────────────────────────────────────────────
async def process_token(conn, bot, session, cfg, token_row: dict):
    """Register a brand-new token into the DB, skip mayhem tokens."""
    mint   = token_row.get("mint")
    name   = token_row.get("name", "")
    symbol = token_row.get("symbol", "")
    if not mint:
        return

    # Skip mayhem tokens
    if is_mayhem_token(token_row):
        log.info(f"Skipped mayhem token: {symbol} ({mint[:8]}...)")
        return

    cur = conn.cursor()
    exists = cur.execute("SELECT 1 FROM tokens WHERE mint=?", (mint,)).fetchone()
    if exists:
        return

    mc  = await fetch_marketcap(session, mint)
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    cur.execute("""
        INSERT OR IGNORE INTO tokens (mint, name, symbol, first_seen, ath_mc, ath_time)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (mint, name, symbol, now, mc if mc > 0 else 0, now))
    conn.commit()
    log.info(f"Registered new token: {symbol} | MC ${mc:,.0f}")


async def process_token_mc(conn, bot, session, cfg, row, current_mc: float):
    """
    Update ATH / dip state and fire alerts based on new rules:
      - ATH must land between min_ath_threshold ($10k) and max_ath_threshold ($350k)
      - ATH must be set within first 24 hours of launch (ath_window)
      - Dip >= dip_pct_required (50%) required
      - Alert only fires AFTER the 24-hour window has closed
    """
    mint             = row["mint"]
    symbol           = row["symbol"] or "???"
    ath              = row["ath_mc"]
    dip_low          = row["dip_low"]
    dipped_50        = bool(row["dipped_50pct"])
    ath_window_closed = bool(row["ath_window_closed"])
    first_seen       = row["first_seen"]

    min_ath  = cfg["min_ath_threshold"]    # $10,000
    max_ath  = cfg["max_ath_threshold"]    # $350,000
    dip_req  = cfg["dip_pct_required"] / 100.0

    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    cur = conn.cursor()

    age_seconds      = now - first_seen
    still_in_window  = age_seconds < ATH_WINDOW_SECONDS

    # ── Mark window as closed once 24h passes ──
    if not ath_window_closed and not still_in_window:
        cur.execute("UPDATE tokens SET ath_window_closed=1 WHERE mint=?", (mint,))
        conn.commit()
        ath_window_closed = True
        log.info(f"24h window closed for {symbol} | ATH locked at ${ath:,.0f}")

    # ── Within 24h window: update ATH if MC is higher and within range ──
    if still_in_window:
        if current_mc > ath and current_mc <= max_ath:
            cur.execute("""
                UPDATE tokens SET ath_mc=?, ath_time=?, dip_low=NULL, dipped_50pct=0
                WHERE mint=?
            """, (current_mc, now, mint))
            conn.commit()
            log.debug(f"ATH update (in window): {symbol} ${ath:,.0f} -> ${current_mc:,.0f}")
        return  # Never alert during the 24h window

    # ── After 24h window: only act if ATH is in valid range ──
    if ath < min_ath or ath > max_ath:
        return  # ATH never hit the target range — ignore this token

    # ── Check for reclaim ──
    if current_mc > ath and dipped_50:
        await send_alert(bot, cfg["telegram_chat_id"], row, current_mc)
        cur.execute("""
            INSERT INTO alert_log (mint, symbol, ath_mc, current_mc, alerted_at)
            VALUES (?, ?, ?, ?, ?)
        """, (mint, symbol, ath, current_mc, now))
        cur.execute("""
            UPDATE tokens
            SET ath_mc=?, ath_time=?, dip_low=NULL, dipped_50pct=0,
                alerted_count=alerted_count+1, last_alert=?
            WHERE mint=?
        """, (current_mc, now, now, mint))
        conn.commit()
        return

    # ── Track dip after window closes ──
    if current_mc < ath:
        new_dip      = current_mc if (dip_low is None or current_mc < dip_low) else dip_low
        dip_fraction = (ath - new_dip) / ath
        newly_dipped = dip_fraction >= dip_req
        cur.execute("""
            UPDATE tokens SET dip_low=?, dipped_50pct=? WHERE mint=?
        """, (new_dip, 1 if newly_dipped else int(dipped_50), mint))
        conn.commit()
        if newly_dipped and not dipped_50:
            log.info(f"Dip threshold met: {symbol} ATH ${ath:,.0f} -> low ${new_dip:,.0f} ({dip_fraction*100:.1f}%)")


# ─────────────────────────────────────────────
# WebSocket listener — new tokens
# ─────────────────────────────────────────────
PUMPPORTAL_WS = "wss://pumpportal.fun/api/data"

async def websocket_listener(conn, mint_queue: asyncio.Queue):
    """Receive new token launch events from PumpPortal (free, no key)."""
    while True:
        try:
            log.info("Connecting to PumpPortal WebSocket...")
            async with websockets.connect(PUMPPORTAL_WS, ping_interval=20) as ws:
                await ws.send(json.dumps({"method": "subscribeNewToken"}))
                log.info("Subscribed to new token stream")
                async for message in ws:
                    try:
                        data = json.loads(message)
                        mint = data.get("mint")
                        if mint:
                            log.info(f"New token received: {data.get('symbol','?')} ({mint[:8]}...)")
                            await mint_queue.put(data)
                    except Exception:
                        pass
        except Exception as e:
            log.warning(f"WebSocket error: {e}. Reconnecting in 5s...")
            await asyncio.sleep(5)


# ─────────────────────────────────────────────
# Polling loop — check tracked tokens
# ─────────────────────────────────────────────
async def token_watcher(conn, bot, session, cfg, mint_queue: asyncio.Queue):
    """Poll all tracked tokens for MC updates and process new arrivals."""
    poll_interval = cfg["poll_interval_seconds"]
    poll_delay    = cfg["token_poll_delay_seconds"]

    while True:
        try:
            # Register any new tokens that arrived via WebSocket
            while not mint_queue.empty():
                tok = mint_queue.get_nowait()
                await process_token(conn, bot, session, cfg, tok)

            # Refresh MC for all tracked tokens
            cur   = conn.cursor()
            rows  = cur.execute("SELECT * FROM tokens").fetchall()
            if rows:
                log.info(f"Polling MC for {len(rows)} tracked tokens...")
            for row in rows:
                mc = await fetch_marketcap(session, row["mint"])
                if mc > 0:
                    await process_token_mc(conn, bot, session, cfg, row, mc)
                await asyncio.sleep(poll_delay)

        except Exception as e:
            log.error(f"Watcher error: {e}", exc_info=True)

        await asyncio.sleep(poll_interval)


async def monitor_loop(cfg: dict):
    conn = init_db(cfg["db_path"])
    bot  = Bot(token=cfg["telegram_bot_token"])

    me = await bot.get_me()
    log.info(f"Telegram bot connected: @{me.username}")
    log.info(f"[STARTED] Monitoring | ATH min: ${cfg['min_ath_threshold']:,} | "
             f"Dip required: {cfg['dip_pct_required']}% | Poll: {cfg['poll_interval_seconds']}s")

    mint_queue = asyncio.Queue()

    async with aiohttp.ClientSession(headers=HEADERS) as session:
        await asyncio.gather(
            websocket_listener(conn, mint_queue),
            token_watcher(conn, bot, session, cfg, mint_queue),
        )


def main():
    cfg = load_config()
    asyncio.run(monitor_loop(cfg))


if __name__ == "__main__":
    main()