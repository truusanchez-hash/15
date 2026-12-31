"""
Cliente de la API de BingX (open-api.bingx.com) para 15M PRO.

- Publicos: contratos swap, velas (klines, con paginacion para backtests)
  y tickers.
- Privados (firmados HMAC-SHA256): equity de la cuenta, posiciones y ordenes
  a mercado con SL/TP preconfigurados.

Doc: https://bingx-api.github.io/docs/
"""
import asyncio
import hashlib
import hmac
import logging
import time
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger("bingx")

BASE_URL = "https://open-api.bingx.com"
# Observado (dic-2026): pedir 1440 devuelve como maximo 1000 velas por peticion.
MAX_KLINE_LIMIT = 1000


class BingXError(Exception):
    pass


class BingXClient:
    def __init__(self, session: aiohttp.ClientSession, api_key: str = "",
                 api_secret: str = "", min_interval: float = 0.04):
        self.session = session
        self.api_key = api_key
        self.api_secret = api_secret
        self._contracts_cache = None
        self._contracts_cache_ts = 0.0
        self._topn_cache = None
        self._topn_cache_key = None
        self._topn_cache_ts = 0.0
        self._last_request_ts = 0.0
        self._lock = asyncio.Lock()
        self._min_interval = min_interval  # espaciado entre peticiones publicas

    # ---------- helpers ----------
    @staticmethod
    def _unwrap(payload: dict) -> object:
        code = payload.get("code", 0)
        if code != 0:
            raise BingXError(f"BingX code={code} msg={payload.get('msg')}")
        return payload.get("data")

    async def _throttle(self):
        async with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_request_ts)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_ts = time.monotonic()

    async def _public_get(self, path: str, params: dict):
        await self._throttle()
        url = f"{BASE_URL}{path}?{urlencode(params)}"
        async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
            payload = await r.json(content_type=None)
        return self._unwrap(payload)

    async def _signed_request(self, method: str, path: str, params: dict):
        if not self.api_key or not self.api_secret:
            raise BingXError("Faltan BINGX_API_KEY / BINGX_API_SECRET")
        params = dict(params)
        params["timestamp"] = int(time.time() * 1000)
        query = urlencode(params)
        signature = hmac.new(
            self.api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()
        url = f"{BASE_URL}{path}?{query}&signature={signature}"
        headers = {"X-BX-APIKEY": self.api_key, "Content-Type": "application/json"}
        async with self.session.request(
            method, url, headers=headers, data=b"" if method == "POST" else None,
            timeout=aiohttp.ClientTimeout(total=15)
        ) as r:
            payload = await r.json(content_type=None)
        return self._unwrap(payload)

    async def _signed_post(self, path: str, params: dict):
        return await self._signed_request("POST", path, params)

    async def _signed_get(self, path: str, params: dict):
        return await self._signed_request("GET", path, params)

    # ---------- publicos ----------
    async def swap_usdt_symbols(self, top_n: int = 0) -> list:
        """Pares perpetual swap USDT. top_n>0 ordena por quoteVolume 24h (cache 1h)."""
        now = time.time()
        cache_key = top_n or 0
        if (self._topn_cache and self._topn_cache_key == cache_key
                and now - self._topn_cache_ts < 3600):
            return self._topn_cache

        if self._contracts_cache and now - self._contracts_cache_ts < 3600:
            pairs = self._contracts_cache
        else:
            data = await self._public_get("/openApi/swap/v2/quote/contracts", {})
            pairs = []
            for c in data or []:
                if str(c.get("currency", "")).upper() == "USDT" and c.get("status") == 1:
                    symbol = c.get("symbol", "")
                    if symbol:
                        pairs.append(symbol)
            self._contracts_cache = pairs
            self._contracts_cache_ts = now
            log.info("Contratos swap USDT en BingX: %d", len(pairs))

        if not top_n:
            return pairs

        scored = []
        for symbol in pairs:
            try:
                t = await self._public_get(
                    "/openApi/swap/v2/quote/ticker", {"symbol": symbol}
                )
                qv = float((t or {}).get("quoteVolume") or 0)
            except (BingXError, TypeError, ValueError):
                qv = 0.0
            scored.append((symbol, qv))
        scored.sort(key=lambda p: -p[1])
        result = [s for s, _ in scored[:top_n]]
        self._topn_cache = result
        self._topn_cache_key = cache_key
        self._topn_cache_ts = now
        log.info("Top %d simbolos por volumen 24h (cacheado 1h)", top_n)
        return result

    async def ticker(self, symbol: str) -> dict:
        """Ticker 24h de un simbolo (quoteVolume, lastPrice, ...)."""
        data = await self._public_get(
            "/openApi/swap/v2/quote/ticker", {"symbol": symbol}
        )
        return data or {}

    async def klines(self, symbol: str, interval: str, limit: int,
                     start_time: int = None, end_time: int = None) -> list:
        """Velas del swap. La ultima vela puede estar SIN CONFIRMAR."""
        params = {"symbol": symbol, "interval": interval,
                  "limit": min(limit, MAX_KLINE_LIMIT)}
        if start_time:
            params["startTime"] = int(start_time)
        if end_time:
            params["endTime"] = int(end_time)
        data = await self._public_get("/openApi/swap/v3/quote/klines", params)
        out = []
        for k in data or []:
            try:
                out.append({
                    "time": int(k["time"]),
                    "open": float(k["open"]),
                    "high": float(k["high"]),
                    "low": float(k["low"]),
                    "close": float(k["close"]),
                    "volume": float(k.get("volume") or 0),
                })
            except (TypeError, ValueError, KeyError):
                continue
        out.sort(key=lambda c: c["time"])
        return out

    async def klines_history(self, symbol: str, interval: str, months: int = 6) -> list:
        """Historial paginado hacia atras (para backtests).

        LIMITES VERIFICADOS (dic-2026, endpoint publico v3 klines):
          - Max ~1000 velas por peticion (pedir mas no da error, devuelve 1000).
          - Profundidad ~9.000-10.000 velas POR SIMBOLO SEA EL TIMEFRAME QUE
            SEA: en 15m son ~100 dias; en 1h, ~374 dias. Pedir mas meses de
            lo disponible devuelve lo que hay.
          - Mas alla del limite, la API devuelve LA MISMA vela de frontera
            una y otra vez -> el guard 'oldest >= prev_oldest' corta el bucle.
        """
        cutoff = int(time.time() * 1000) - months * 30 * 86_400_000
        all_rows: list = []
        end_time = None
        prev_oldest = None
        while True:
            batch = await self.klines(symbol, interval, MAX_KLINE_LIMIT,
                                      end_time=end_time)
            if not batch:
                break
            all_rows = batch + all_rows
            oldest = batch[0]["time"]
            if oldest <= cutoff:
                break
            if prev_oldest is not None and oldest >= prev_oldest:
                break  # la API no avanza: limite de historico alcanzado
            prev_oldest = oldest
            end_time = oldest - 1
            if len(all_rows) > 40_000:  # limite de seguridad
                break
        seen = {}
        for row in all_rows:
            seen[row["time"]] = row
        return [seen[t] for t in sorted(seen)]

    # ---------- privados (trading) ----------
    async def account_equity(self, margin_coin: str = "USDT") -> float:
        """Equity de la cuenta swap. Best-effort: 0.0 si no se puede leer."""
        try:
            data = await self._signed_get("/openApi/swap/v2/user/account", {})
            for acc in data or []:
                if str(acc.get("marginCoin", "")).upper() == margin_coin.upper():
                    for field in ("accountEquity", "equity", "crossMarginWallet"):
                        v = acc.get(field)
                        if v is not None:
                            try:
                                return float(v)
                            except (TypeError, ValueError):
                                continue
            return 0.0
        except BingXError as e:
            log.warning("account_equity: %s", e)
            return 0.0

    async def position_size(self, symbol: str) -> float:
        """Tamano neto de la posicion (0 si no hay). Best-effort."""
        try:
            data = await self._signed_get(
                "/openApi/swap/v2/user/position", {"symbol": symbol}
            )
            total = 0.0
            for p in data or []:
                if str(p.get("symbol", "")).upper() == symbol.upper():
                    try:
                        total += float(p.get("size") or 0)
                    except (TypeError, ValueError):
                        pass
            return total
        except BingXError as e:
            log.debug("position_size %s: %s", symbol, e)
            return 0.0

    async def place_market_order(self, symbol: str, side: str, position_side: str,
                                 size: float, sl_price: float = None,
                                 tp_price: float = None,
                                 reduce_only: bool = False) -> dict:
        """
        Orden a mercado en swap.
        side: BUY | SELL; positionSide: LONG | SHORT (modo hedge).
        sl_price/tp_price -> presetStopLossPrice / presetTakeProfitPrice.
        """
        params = {
            "symbol": symbol,
            "side": side,
            "positionSide": position_side,
            "type": "MARKET",
            "marginCoin": "USDT",
            "size": f"{size}",
        }
        if sl_price:
            params["presetStopLossPrice"] = f"{sl_price}"
        if tp_price:
            params["presetTakeProfitPrice"] = f"{tp_price}"
        if reduce_only:
            params["reduceOnly"] = "true"
        log.warning("ORDEN REAL -> %s", params)
        return await self._signed_post("/openApi/swap/v2/trade/order", params)