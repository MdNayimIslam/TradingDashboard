# ==============================================================
# ✅ AUTO TRADING BOT (Binance Live/Testnet)
# Dynamic Config + Risk Management + Trade Logging
# ==============================================================

import time, csv, sqlite3
from datetime import datetime
from pathlib import Path
import yaml
import pandas as pd
import streamlit as st  # only for secrets.toml fallback

from src.execution.live_broker import LiveBroker
from src.data.connectors.binance import fetch_ohlcv
from src.strategies.rsi_ma import rsi_ma_signals

# === CONFIG PATH ===
CONFIG_PATH = Path("config/config.yaml")
DB_PATH = Path("trades.db")

# === DATABASE INIT ===
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cur = conn.cursor()
cur.execute(
    """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time TEXT,
    symbol TEXT,
    signal TEXT,
    price REAL,
    qty REAL,
    balance REAL,
    pnl REAL
)
"""
)
conn.commit()

# === Trade Logger (CSV + DB) ===
def log_trade(symbol, signal, price, balance, qty, pnl=None):
    # CSV log
    with open("trade_log.csv", "a", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([datetime.now(), symbol, signal, price, qty, balance, pnl])

    # DB log
    cur.execute(
        """INSERT INTO trades (time, symbol, signal, price, qty, balance, pnl)
           VALUES (?,?,?,?,?,?,?)""",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), symbol, signal, price, qty, balance, pnl),
    )
    conn.commit()

# === Load Config Function ===
def load_config():
    try:
        return yaml.safe_load(CONFIG_PATH.read_text()) or {}
    except Exception as e:
        print(f"⚠️ Config load failed: {e}")
        return {}

# === INIT CONFIG ===
CFG = load_config()
API_CFG   = CFG.get("api", {})
STRAT     = CFG.get("strategy", {})
TRADE_CFG = CFG.get("trade", {})
RISK      = CFG.get("risk", {})

# === API CREDENTIALS ===
try:
    API_KEY = st.secrets["API_KEY"]
    API_SECRET = st.secrets["API_SECRET"]
except KeyError:
    API_KEY = API_CFG.get("key") or ""
    API_SECRET = API_CFG.get("secret") or ""

SANDBOX = API_CFG.get("sandbox", True)
SYMBOL  = API_CFG.get("symbol", "BTC/USDT")
TIMEFRAME = 60   # seconds between checks

# === INIT BROKER ===
broker = LiveBroker(
    exchange_id="binance",
    api_key=API_KEY,
    secret=API_SECRET,
    sandbox=SANDBOX,
    recv_window_ms=10000,
)

# === STATE ===
last_order = None
entry_price = None
stop_loss = None
take_profit = None

print(f"🚀 Auto Trading Bot Started for {SYMBOL}...\n")

while True:
    try:
        # 🔄 RELOAD CONFIG EACH LOOP
        CFG = load_config()
        API_CFG   = CFG.get("api", {})
        STRAT     = CFG.get("strategy", {})
        TRADE_CFG = CFG.get("trade", {})
        RISK      = CFG.get("risk", {})

        SYMBOL = API_CFG.get("symbol", SYMBOL)
        RISK_PER_TRADE = RISK.get("risk_per_trade", 0.01)
        STOP_LOSS_PCT  = TRADE_CFG.get("stop_loss_pct", 0.02)
        TAKE_PROFIT_PCT= TRADE_CFG.get("take_profit_pct", 0.04)

        # === PRICE TICK ===
        ticker = broker.fetch_ticker(SYMBOL)
        price = ticker["last"]
        print(f"[{datetime.now().strftime('%H:%M:%S')}] 📈 {SYMBOL} Price: {price}")

        # === INDICATORS ===
        lookback = max(
            STRAT.get("ma_len", 100),
            STRAT.get("rsi_len", 14),
            STRAT.get("atr_len", 14)
        ) + 5

        ohlcv = fetch_ohlcv(SYMBOL, timeframe="1m", limit=lookback)
        df = pd.DataFrame(ohlcv, columns=["timestamp","open","high","low","close","volume"])

        sig_series, ind = rsi_ma_signals(
            df,
            STRAT.get("rsi_len", 14),
            STRAT.get("ma_len", 50),
            STRAT.get("atr_len", 14),
            STRAT.get("use_atr_filter", False),
            STRAT.get("atr_thresh", 0.0),
            STRAT.get("rsi_buy_below", 20),
            STRAT.get("rsi_sell_above", 75),
        )

        sig_val = int(sig_series.iloc[-1])
        signal = "buy" if sig_val == 1 else "sell" if sig_val == -1 else "hold"
        rsi_val = ind["rsi"].iloc[-1]

        print(f"📊 Signal: {signal.upper()} | RSI={rsi_val:.2f}")

        # === BALANCE & POSITION SIZING ===
        base, quote = SYMBOL.split("/")
        bal = broker.fetch_balance()
        base_free  = float(bal.get(base, {}).get("free", 0.0))
        quote_free = float(bal.get(quote, {}).get("free", 0.0))

        if signal == "buy" and not last_order:
            trade_capital = quote_free * RISK_PER_TRADE
            qty = trade_capital / price
            if price * qty >= 10:
                broker.create_order(SYMBOL, "buy", "market", qty)
                last_order = "buy"
                entry_price = price
                stop_loss   = entry_price * (1 - STOP_LOSS_PCT)
                take_profit = entry_price * (1 + TAKE_PROFIT_PCT)
                print(f"✅ BUY at {price} | SL={stop_loss:.2f}, TP={take_profit:.2f}")
                log_trade(SYMBOL, "BUY", price, quote_free, qty)

        elif signal == "sell" and last_order == "buy":
            qty = base_free * RISK_PER_TRADE
            if price * qty >= 10:
                broker.create_order(SYMBOL, "sell", "market", qty)
                last_order = None
                entry_price, stop_loss, take_profit = None, None, None
                print(f"✅ SELL at {price}")
                log_trade(SYMBOL, "SELL", price, quote_free, qty)

        elif last_order == "buy":
            # Stop Loss / Take Profit
            qty = base_free * RISK_PER_TRADE
            if price <= stop_loss:
                print("⛔ Stop-Loss triggered!")
                broker.create_order(SYMBOL, "sell", "market", qty)
                last_order = None
                log_trade(SYMBOL, "STOP_LOSS", price, quote_free, qty)

            elif price >= take_profit:
                print("🎯 Take-Profit triggered!")
                broker.create_order(SYMBOL, "sell", "market", qty)
                last_order = None
                log_trade(SYMBOL, "TAKE_PROFIT", price, quote_free, qty)
            else:
                print("⚪ Holding position...")

        else:
            print("⚪ No trade executed this round")

        time.sleep(TIMEFRAME)

    except KeyboardInterrupt:
        print("👋 Exiting bot safely...")
        break
    except Exception as e:
        print(f"⚠️ Error: {e}")
        time.sleep(5)
