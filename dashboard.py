# ==============================================================
# 📊 Auto Trading Bot Dashboard (Streamlit + Binance + RSI-MA)
# ==============================================================

import streamlit as st
import pandas as pd
import sqlite3
from datetime import datetime
from pathlib import Path
import yaml
import time
import plotly.graph_objects as go
import copy

from src.execution.live_broker import LiveBroker
from src.data.connectors.binance import fetch_ohlcv
from src.strategies.rsi_ma import rsi_ma_signals

# --------------------------------------------------------------
# 🎨 Page Config
# --------------------------------------------------------------
st.set_page_config(page_title="Auto Trading Bot Dashboard", layout="wide")
st.markdown("<h1 style='text-align:center;'>Auto Trading Dashboard</h1>", unsafe_allow_html=True)

# ==============================================================
# 🔧 Load Configuration
# ==============================================================
CONFIG_PATH = Path("config/config.yaml")
CFG = yaml.safe_load(CONFIG_PATH.read_text())
DEFAULT_CFG = copy.deepcopy(CFG)

STRAT = CFG["strategy"]
TRADE_CFG = CFG["trade"]
RISK_CFG = CFG["risk"]
API_CFG = CFG["api"]

# === API Credentials ===
try:
    API_KEY = st.secrets["API_KEY"]
    API_SECRET = st.secrets["API_SECRET"]
except KeyError:
    API_KEY = st.secrets["general"]["API_KEY"]
    API_SECRET = st.secrets["general"]["API_SECRET"]

SANDBOX = API_CFG.get("sandbox", True)

# ==============================================================
# 🤝 Initialize Broker
# ==============================================================
broker = LiveBroker(
    exchange_id="binance",
    api_key=API_KEY,
    secret=API_SECRET,
    sandbox=SANDBOX,
    recv_window_ms=10000,
)

# ==============================================================
# 🗄️ Setup Database
# ==============================================================
conn = sqlite3.connect("trades.db", check_same_thread=False)
cur = conn.cursor()
cur.execute(
    """
CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT,
        ref_id TEXT,
        time TEXT,
        symbol TEXT,
        signal TEXT,
        price REAL,
        qty REAL,
        filled_qty REAL,
        balance REAL,
        rsi REAL,
        pnl REAL
    )
"""
)
conn.commit()

# ==============================================================
# 🧭 Sidebar Config Editor
# ==============================================================
st.sidebar.header("⚙️ Config Editor")

try:
    markets = broker.load_markets()
    pairs = sorted(markets.keys())
except Exception:
    pairs = ["BTC/USDT", "ETH/USDT", "ETH/BTC", "SOL/USDT"]

API_CFG["symbol"] = st.sidebar.selectbox(
    "Trading Pair", pairs, index=pairs.index(API_CFG.get("symbol", pairs[0]))
)
API_CFG["sandbox"] = st.sidebar.checkbox("Sandbox Mode", value=API_CFG.get("sandbox", True))
symbol = API_CFG["symbol"]
base, quote = symbol.split("/")

# === Preset Buttons ===
def apply_preset(preset):
    if preset == "safe":
        STRAT["rsi_buy_below"], STRAT["rsi_sell_above"] = 25, 75
        TRADE_CFG["stop_loss_pct"], TRADE_CFG["take_profit_pct"] = 0.03, 0.06
    elif preset == "balanced":
        STRAT["rsi_buy_below"], STRAT["rsi_sell_above"] = 30, 70
        TRADE_CFG["stop_loss_pct"], TRADE_CFG["take_profit_pct"] = 0.05, 0.10
    elif preset == "aggressive":
        STRAT["rsi_buy_below"], STRAT["rsi_sell_above"] = 45, 55
        TRADE_CFG["stop_loss_pct"], TRADE_CFG["take_profit_pct"] = 0.08, 0.20
    with open(CONFIG_PATH, "w") as f: yaml.dump(CFG, f)

if st.sidebar.button("🟢 Safe Preset"): apply_preset("safe")
if st.sidebar.button("🟡 Balanced Preset"): apply_preset("balanced")
if st.sidebar.button("🔴 Aggressive Preset"): apply_preset("aggressive")

# === Risk Config ===
st.sidebar.subheader("Risk Config")
RISK_CFG["fee_pct"] = st.sidebar.number_input("Fee %", 0.0, 0.01, float(RISK_CFG["fee_pct"]), 0.0001)
RISK_CFG["slippage_pct"] = st.sidebar.number_input("Slippage %", 0.0, 0.01, float(RISK_CFG["slippage_pct"]), 0.0001)
RISK_CFG["max_leverage"] = st.sidebar.number_input("Max Leverage", 1, 125, int(RISK_CFG["max_leverage"]))
RISK_CFG["max_open_trades"] = st.sidebar.number_input("Max Open Trades", 1, 20, int(RISK_CFG["max_open_trades"]))
RISK_CFG["daily_loss_limit"] = st.sidebar.number_input("Daily Loss Limit", 1, 100, int(RISK_CFG["daily_loss_limit"]))

# === Strategy Config ===
st.sidebar.subheader("Strategy Config (RSI-MA)")
STRAT["ma_len"] = st.sidebar.slider("MA Length", 5, 500, int(STRAT["ma_len"]))
STRAT["rsi_len"] = st.sidebar.slider("RSI Length", 5, 100, int(STRAT["rsi_len"]))
STRAT["atr_len"] = st.sidebar.slider("ATR Length", 5, 100, int(STRAT["atr_len"]))
STRAT["use_atr_filter"] = st.sidebar.checkbox("Use ATR Filter", value=STRAT.get("use_atr_filter", False))
STRAT["atr_thresh"] = st.sidebar.number_input("ATR Threshold", 0.001, 5.0, float(STRAT["atr_thresh"]), 0.001)
STRAT["rsi_buy_below"] = st.sidebar.slider("RSI Buy Below", 10, 50, int(STRAT["rsi_buy_below"]))
STRAT["rsi_sell_above"] = st.sidebar.slider("RSI Sell Above", 50, 90, int(STRAT["rsi_sell_above"]))
STRAT["lookback"] = st.sidebar.slider("Lookback (candles)", 20, 500, int(STRAT["lookback"]))

# === Trade Config ===
st.sidebar.subheader("Trade Config")
TRADE_CFG["quantity_pct"] = st.sidebar.number_input("Trade Quantity %", 0.01, 1.0, float(TRADE_CFG["quantity_pct"]), 0.01)
TRADE_CFG["stop_loss_pct"] = st.sidebar.number_input("Stop Loss %", 0.001, 0.2, float(TRADE_CFG["stop_loss_pct"]), 0.001)
TRADE_CFG["take_profit_pct"] = st.sidebar.number_input("Take Profit %", 0.01, 0.5, float(TRADE_CFG["take_profit_pct"]), 0.01)

if st.sidebar.button("🔄 Reset to Default"):
    STRAT.update(DEFAULT_CFG["strategy"])
    TRADE_CFG.update(DEFAULT_CFG["trade"])
    RISK_CFG.update(DEFAULT_CFG["risk"])
    API_CFG.update(DEFAULT_CFG["api"])
    with open(CONFIG_PATH, "w") as f: yaml.dump(DEFAULT_CFG, f)

if st.sidebar.button("💾 Save Config"):
    with open(CONFIG_PATH, "w") as f: yaml.dump(CFG, f)

# ==============================================================
# 📦 Variables & State
# ==============================================================
trade_log = []
acct_bal = broker.fetch_balance()
usdt_bal = acct_bal.get("USDT", {}).get("free", 0.0) if isinstance(acct_bal.get("USDT"), dict) else 0.0
open_trades = []

# === Restore Open Trades ===
cur.execute(
    """SELECT order_id, price FROM trades
       WHERE signal='BUY' AND symbol=? AND order_id NOT IN (
         SELECT ref_id FROM trades WHERE signal='SELL' AND ref_id IS NOT NULL
       )""",
    (symbol,),
)
rows = cur.fetchall()
open_trades = [{"price": r[1], "order_id": r[0]} for r in rows]
max_open_trades = RISK_CFG["max_open_trades"]

# ==============================================================
# 🔝 Top Metrics (Markdown instead of st.metric)
# ==============================================================
col1, col2, col3 = st.columns([1, 1, 1])

with col1:
    live_price_box = st.empty()
with col2:
    signal_box = st.empty()
with col3:
    balance_box = st.empty()

# ==============================================================
# 📑 Trade History + Charts
# ==============================================================
st.markdown("### 📑 Trade History")
history_table = st.empty()
st.markdown("### 📈 Performance Charts")
rsi_chart = st.empty()

# === Sidebar placeholders (single location outputs) ===
bot_status_box = st.sidebar.empty()
balances_box = st.sidebar.empty()
alert_box = st.sidebar.empty()

# ==============================================================
# 🔄 Main Live Loop
# ==============================================================
while True:
    try:
        acct_bal = broker.fetch_balance()

        # === Price ===
        ticker = broker.fetch_ticker(symbol)
        price = ticker["last"]

        # === Indicators with fallback ===
        lookback = STRAT["lookback"]
        ohlcv = []
        for tf in ["1m", "5m", "15m"]:
            try:
                ohlcv = fetch_ohlcv(symbol, timeframe=tf, limit=lookback)
                if ohlcv: break
            except Exception:
                continue

        if not ohlcv:
            alert_box.warning(f"No OHLCV data available for {symbol} (1m/5m/15m).")
            time.sleep(5)
            continue

        df = pd.DataFrame(ohlcv, columns=["timestamp","open","high","low","close","volume"])
        df["time"] = pd.to_datetime(df["timestamp"], unit="ms")

        sig_series, indicators = rsi_ma_signals(
            df, STRAT["rsi_len"], STRAT["ma_len"], STRAT["atr_len"],
            STRAT["use_atr_filter"], STRAT["atr_thresh"],
            STRAT["rsi_buy_below"], STRAT["rsi_sell_above"],
        )

        rsi_val = indicators["rsi"].iloc[-1]
        buy_level, sell_level = STRAT["rsi_buy_below"], STRAT["rsi_sell_above"]

        # === Signal Rule ===
        if rsi_val <= buy_level and len(open_trades) < max_open_trades:
            signal = "BUY"
        elif rsi_val >= sell_level and len(open_trades) > 0:
            signal = "SELL"
        else:
            signal = "HOLD"

        # === Update Metrics
        base_free = acct_bal.get(base, {}).get("free", 0.0) if isinstance(acct_bal.get(base), dict) else 0.0
        quote_free = acct_bal.get(quote, {}).get("free", 0.0) if isinstance(acct_bal.get(quote), dict) else 0.0

        live_price_box.markdown(f"### 📈 Live Price\n**{price:.2f} {symbol}**")
        signal_box.markdown(f"### 📊 Signal\n**{signal}**")
        balance_box.markdown(f"### 💰 Balance\n**{base_free:.4f} {base} | {quote_free:.2f} {quote}**")

        # === Bot Status Sidebar ===
        bot_status_box.markdown(f"""
**🤖 Bot Status**
- 📦 Restored {len(open_trades)} open BUY trades  
- 📊 Live RSI: {rsi_val:.2f}  
- 🟢 Buy Level RSI: {buy_level}  
- 🔴 Sell Level RSI: {sell_level}  
- ✅ Total Buys: {len(open_trades)}/{max_open_trades}  
- 🔒 Open Trades: {len(open_trades)}  
""")

        # === Balances Sidebar ===
        try:
            balances_df = pd.DataFrame([
                {"asset": k, "free": v.get("free", 0.0), "used": v.get("used", 0.0)}
                for k, v in acct_bal.items() if isinstance(v, dict)
            ])
            balances_box.dataframe(balances_df, height=260)
        except Exception as e:
            balances_box.error(f"⚠️ Balance Error: {e}")

        # === Update Trade History Table ===
        cur.execute(
            "SELECT time, symbol, signal, price, qty, balance, rsi, pnl FROM trades ORDER BY id DESC LIMIT 20"
        )
        rows = cur.fetchall()

        if rows:
            df_history = pd.DataFrame(
                rows, columns=["Time", "Symbol", "Signal", "Price", "Qty", "Balance", "RSI", "PnL"]
            )
            df_history["Time"] = pd.to_datetime(df_history["Time"])
            history_table.dataframe(df_history, height=300)
        else:
            history_table.info("📭 No trades yet.")

        # === RSI Chart (unique key per symbol)
        if not df.empty:
            rsi_fig = go.Figure()
            rsi_fig.add_trace(go.Scatter(x=df["time"], y=indicators["rsi"], mode="lines", name="RSI"))
            rsi_fig.add_hline(y=buy_level, line_dash="dot", line_color="green", annotation_text="Buy")
            rsi_fig.add_hline(y=sell_level, line_dash="dot", line_color="red", annotation_text="Sell")

            rsi_chart.plotly_chart(rsi_fig, use_container_width=True, key=f"rsi_chart_{symbol}")

        time.sleep(5)

    except Exception as e:
        alert_box.error(f"⚠️ Error: {e}")
        time.sleep(1)
