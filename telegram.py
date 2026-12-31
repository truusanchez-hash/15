"""Envio de mensajes a Telegram (HTML). Silencioso si no hay token."""
import logging

import aiohttp

from config import cfg

log = logging.getLogger("telegram")


async def send_text(session: aiohttp.ClientSession, text: str) -> bool:
    """Envia un mensaje al chat configurado. Devuelve True si envio ok."""
    if not cfg.TG_TOKEN or not cfg.TG_CHAT_ID:
        log.debug("Telegram sin configurar, mensaje no enviado: %s", text[:80])
        return False
    url = f"https://api.telegram.org/bot{cfg.TG_TOKEN}/sendMessage"
    payload = {
        "chat_id": cfg.TG_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        async with session.post(url, json=payload,
                                timeout=aiohttp.ClientTimeout(total=15)) as r:
            data = await r.json(content_type=None)
            if not data.get("ok"):
                log.warning("Telegram respondio: %s", data)
                return False
            return True
    except Exception as e:  # noqa: BLE001
        log.warning("Error enviando a Telegram: %s", e)
        return False