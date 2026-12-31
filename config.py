"""
Configuracion del bot 15M PRO (variables de entorno).
Timeframe por defecto: 15 minutos.
"""
import os


def _b(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _i(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _s(name, default=""):
    return os.environ.get(name, default).strip()


class Cfg:
    # ---- BingX ----
    BINGX_API_KEY = _s("BINGX_API_KEY")
    BINGX_API_SECRET = _s("BINGX_API_SECRET")

    # ---- Telegram ----
    TG_TOKEN = _s("TELEGRAM_BOT_TOKEN")
    TG_CHAT_ID = _s("TELEGRAM_CHAT_ID")

    # ---- Trading ----
    TRADE_ENABLED = _b("TRADE_ENABLED", False)
    MARGIN_COIN = _s("MARGIN_COIN", "USDT")
    LEVERAGE = _i("LEVERAGE", 3)
    RISK_PCT = _f("RISK_PCT", 1.0)                # % del equity arriesgado por trade
    FALLBACK_NOTIONAL_USDT = _f("FALLBACK_NOTIONAL_USDT", 100.0)
    MAX_CONCURRENT = _i("MAX_CONCURRENT", 3)      # posiciones abiertas simultaneas
    DAILY_MAX_TRADES = _i("DAILY_MAX_TRADES", 6)  # trades maximos por dia UTC
    SYMBOL_COOLDOWN_BARS = _i("SYMBOL_COOLDOWN_BARS", 8)  # velas de enfriamiento por par

    # ---- Escaneo ----
    SCAN_INTERVAL_SEC = _i("SCAN_INTERVAL_SEC", 60)
    INTERVAL = _s("CANDLE_INTERVAL", "15m")
    KLINE_LIMIT = _i("KLINE_LIMIT", 500)
    MAX_SYMBOLS = _i("MAX_SYMBOLS", 0)            # 0 = todos; N = top N por volumen
    SYMBOL_FILTER = [x.strip().upper() for x in _s("SYMBOL_FILTER").split(",") if x.strip()]
    TOP_SIGNALS = _i("TOP_SIGNALS", 3)            # 0 = enviar todas
    CONCURRENCY = _i("CONCURRENCY", 6)            # peticiones simultaneas

    # ---- Estrategia 15M PRO ----
    UT_MULT_BUY = _f("UT_MULT_BUY", 2.0)
    UT_ATR_BUY = _i("UT_ATR_BUY", 1)
    UT_MULT_SELL = _f("UT_MULT_SELL", 2.0)
    UT_ATR_SELL = _i("UT_ATR_SELL", 1)
    ATR_REF = _i("ATR_REF", 14)                   # ATR de referencia (SL/TP y score)
    ADX_PERIOD = _i("ADX_PERIOD", 14)
    ADX_MIN = _i("ADX_MIN", 20)                   # regimen minimo (evita rango lateral)
    EMA_FAST = _i("EMA_FAST", 50)
    EMA_SLOW = _i("EMA_SLOW", 200)
    HTF_EMA = _i("HTF_EMA", 50)
    HTF_FACTOR = _i("HTF_FACTOR", 4)              # 4 x 15m = 1h
    VOL_MIN_RATIO = _f("VOL_MIN_RATIO", 1.2)      # volumen senal vs SMA(20)
    MIN_SCORE = _f("MIN_SCORE", 60.0)             # score minimo para enviar (0-100)
    SL_ATR = _f("SL_ATR", 1.5)                    # stop = entrada -/+ SL_ATR * ATR
    TP1_R = _f("TP1_R", 1.0)                      # TP1 en multiplos de R
    TP2_R = _f("TP2_R", 2.0)                      # TP2 en multiplos de R
    REQUIRE_HTF = _b("REQUIRE_HTF", True)         # exigir alineacion 1h
    RSI_PERIOD = _i("RSI_PERIOD", 14)

    # ---- Costes (backtest y sizing) ----
    TAKER_FEE = _f("TAKER_FEE", 0.0005)           # 0.05% BingX contracts
    MAKER_FEE = _f("MAKER_FEE", 0.0002)           # 0.02% ordenes limite
    SLIPPAGE = _f("SLIPPAGE", 0.0005)             # 0.05%
    LIMIT_OFFSET_ATR = _f("LIMIT_OFFSET_ATR", 0.1)  # offset de la limit sugerida

    # ---- Aprendizaje ----
    LEARNING_ENABLED = _b("LEARNING_ENABLED", True)
    LEARNING_FILE = _s("LEARNING_FILE", "./data/learning.json")
    LEARN_RESOLVE_EVERY = _i("LEARN_RESOLVE_EVERY", 5)  # resolver cada N ciclos
    LEARN_SUMMARY = _b("LEARN_SUMMARY", True)           # resumen diario por Telegram

    # ---- Universo ----
    UNIVERSE_MIN_VOLUME_USDT = _f("UNIVERSE_MIN_VOLUME_USDT", 0.0)  # 0 = sin filtro
    TRADE_HOURS_UTC = _s("TRADE_HOURS_UTC")   # p.ej. "13,14,15,16,17"; vacio = todas

    # ---- Estado ----
    STATE_FILE = _s("STATE_FILE", "./data/state.json")


cfg = Cfg()