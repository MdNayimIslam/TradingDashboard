from __future__ import annotations
from typing import Any, Dict, Optional
import time, os, uuid, logging

try:
    import ccxt
except Exception:
    ccxt = None

log = logging.getLogger("live_broker")
log.setLevel(logging.INFO)


class LiveBroker:
    def __init__(
        self,
        exchange_id: str = "binance",
        api_key: Optional[str] = None,
        secret: Optional[str] = None,
        password: Optional[str] = None,
        sandbox: bool = True,
        recv_window_ms: int = 5000,
        retries: int = 5,
        backoff: float = 0.5,
        enable_time_sync: bool = True,
        client_id_prefix: str = "bot",
        **kwargs: Any,
    ):
        if ccxt is None:
            raise ImportError("ccxt is not installed. Please `pip install ccxt`.")
        if not hasattr(ccxt, exchange_id):
            raise ValueError(f"Exchange {exchange_id} not supported by ccxt.")

        # === build exchange instance ===
        ex = getattr(ccxt, exchange_id)({
            "apiKey": api_key or os.getenv("API_KEY", ""),
            "secret": secret or os.getenv("API_SECRET", ""),
            "password": password or os.getenv("API_PASSWORD", ""),
            "enableRateLimit": True,
            "options": {
                "adjustForTimeDifference": True,
                "recvWindow": recv_window_ms
            },
            **kwargs,
        })

        if sandbox and hasattr(ex, "set_sandbox_mode"):
            ex.set_sandbox_mode(True)

        self.exchange = ex
        self.retries = retries
        self.backoff = backoff
        self.recv_window_ms = recv_window_ms
        self.client_id_prefix = client_id_prefix
        self.enable_time_sync = enable_time_sync
        self._last_server_time = None
        self._time_drift_ms = 0

        try:
            self.exchange.load_markets()
        except Exception as e:
            log.warning(f"⚠️ Market load failed: {e}")

        if self.enable_time_sync and hasattr(self.exchange, "fetch_time"):
            try:
                self._sync_time()
                self.exchange.milliseconds = self.now_ms
            except Exception as e:
                log.warning(f"⚠️ Time sync failed: {e}")

    # -------- Time Utilities --------
    def _sync_time(self):
        t0 = time.time()
        server_ms = int(self.exchange.fetch_time())
        t1 = time.time()
        rtt_ms = (t1 - t0) * 1000.0
        local_ms = ((t0 + t1) / 2.0) * 1000.0
        self._last_server_time = server_ms
        self._time_drift_ms = server_ms - local_ms
        log.info(f"⏱️ Time drift ≈ {self._time_drift_ms:.1f} ms, RTT ≈ {rtt_ms:.1f} ms")

    def now_ms(self):
        if self._last_server_time is None:
            return int(time.time() * 1000)
        return int(time.time() * 1000 + self._time_drift_ms)

    # -------- Retry Wrapper --------
    def _retry(self, fn, *args, **kwargs):
        delay = self.backoff
        last = None
        for i in range(self.retries):
            try:
                return fn(*args, **kwargs)
            except Exception as e:
                last = e
                log.warning(f"{fn.__name__} failed ({i+1}/{self.retries}): {e}")
                time.sleep(delay)
                delay *= 2
        raise last

    # -------- Precision Helpers --------
    def new_client_order_id(self) -> str:
        return f"{self.client_id_prefix}-{uuid.uuid4().hex[:16]}"

    def _amount_to_precision(self, symbol: str, amount: float) -> float:
        try:
            return float(self.exchange.amount_to_precision(symbol, float(amount)))
        except Exception:
            return float(amount)

    def _price_to_precision(self, symbol: str, price: float) -> float:
        try:
            return float(self.exchange.price_to_precision(symbol, float(price)))
        except Exception:
            return float(price)

    # -------- Core Trading --------
    def create_order(self, symbol: str, side: str, type_: str, amount: float,
                     price: Optional[float] = None,
                     params: Optional[Dict[str, Any]] = None):
        params = dict(params or {})
        if "clientOrderId" not in params:
            params["clientOrderId"] = self.new_client_order_id()

        amt = self._amount_to_precision(symbol, amount)
        px = None
        if price is not None and type_.lower() != "market":
            px = self._price_to_precision(symbol, price)

        order = self._retry(self.exchange.create_order, symbol, type_, side, amt, px, params)
        order_id = order.get("id") or order.get("orderId") or params["clientOrderId"]
        order["orderId"] = order_id
        return order

    def cancel_order(self, id: str, symbol: str, params: Optional[Dict[str, Any]] = None):
        return self._retry(self.exchange.cancel_order, id, symbol, params or {})

    def fetch_order(self, id: str, symbol: str, params: Optional[Dict[str, Any]] = None):
        return self._retry(self.exchange.fetch_order, id, symbol, params or {})

    def fetch_open_orders(self, symbol: Optional[str] = None):
        return self._retry(self.exchange.fetch_open_orders, symbol)

    def fetch_balance(self):
        return self._retry(self.exchange.fetch_balance)

    def fetch_ticker(self, symbol: str):
        return self._retry(self.exchange.fetch_ticker, symbol)

    def load_markets(self):
        return self._retry(self.exchange.load_markets)

    # -------- Account Overview --------
    def fetch_account_overview(self, include_futures: bool = True) -> Dict[str, Any]:
        bal = self.fetch_balance()
        spot, ticker_cache, total_equity = {}, {}, 0.0

        def get_price_in_usdt(asset: str) -> Optional[float]:
            if asset in ("USDT", "BUSD"):
                return 1.0
            try:
                t = self.fetch_ticker(f"{asset}/USDT")
                return float(t.get("last", t.get("close", 0.0)))
            except Exception:
                try:
                    t2 = self.fetch_ticker(f"{asset}/BTC")
                    btc_price = ticker_cache.get("BTC/USDT")
                    if btc_price is None:
                        btc_price = float(self.fetch_ticker("BTC/USDT")["last"])
                        ticker_cache["BTC/USDT"] = btc_price
                    return float(t2.get("last", 0.0)) * btc_price
                except Exception:
                    return None

        for asset, tot in bal.get("total", {}).items():
            if not tot: continue
            fr, us, t = bal["free"].get(asset, 0.0), bal["used"].get(asset, 0.0), float(tot)
            price = ticker_cache.get(f"{asset}/USDT") or get_price_in_usdt(asset)
            if price: ticker_cache[f"{asset}/USDT"] = price
            usdt_value = t * (price or 0.0)
            spot[asset] = {"free": fr, "used": us, "total": t, "usdt_value": usdt_value}
            total_equity += usdt_value

        futures_info = None
        if include_futures:
            try:
                futures_info = self._retry(self.exchange.fetch_balance, {"type": "future"})
            except Exception:
                pass

        return {
            "spot": spot,
            "total_spot_equity": total_equity,
            "futures": futures_info,
            "server_time": self.now_ms(),
        }

    # -------- Extra Utilities --------
    def update_credentials(self, api_key=None, secret=None, password=None, sandbox=None):
        if api_key: self.exchange.apiKey = api_key
        if secret: self.exchange.secret = secret
        if password: self.exchange.password = password
        if sandbox is not None and hasattr(self.exchange, "set_sandbox_mode"):
            self.exchange.set_sandbox_mode(sandbox)
        log.info("🔑 Credentials updated")

    def reconnect(self):
        try:
            self.exchange.load_markets()
            if self.enable_time_sync and hasattr(self.exchange, "fetch_time"):
                self._sync_time()
                self.exchange.milliseconds = self.now_ms
            log.info("🔄 Broker reconnected & markets reloaded")
        except Exception as e:
            log.error(f"Reconnect failed: {e}")

    def export_account_overview(self, path="account_snapshot.csv"):
        ov = self.fetch_account_overview()
        try:
            import pandas as pd
            rows = [{"asset": a, **info} for a, info in ov["spot"].items()]
            pd.DataFrame(rows).sort_values("usdt_value", ascending=False).to_csv(path, index=False)
            log.info(f"💾 Account snapshot saved to {path}")
        except Exception as e:
            log.error(f"Export failed: {e}")
        return path
