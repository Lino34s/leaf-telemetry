"""Leaf Telemetry: receive Car Scanner CSV exports."""
import asyncio
import logging
from pathlib import Path

from aiohttp import web

from homeassistant.components import persistent_notification, webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_WEBHOOK_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MAX_BYTES, SIGNAL
from .ingest import InvalidFile, store

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    state = Store(hass, 1, DOMAIN)
    data = hass.data[DOMAIN] = {"last": await state.async_load()}
    raw_dir = Path(hass.config.path(DOMAIN, "raw"))
    lock = asyncio.Lock()

    async def handle(hass: HomeAssistant, webhook_id: str, request) -> web.Response:
        body = bytearray()
        async for chunk in request.content.iter_chunked(65536):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                return web.json_response({"status": "error", "error": "file too large"}, status=413)
        name = request.query.get("name") or request.headers.get("X-Filename", "")
        try:
            async with lock:
                result = await hass.async_add_executor_job(store, bytes(body), name, raw_dir)
        except InvalidFile as err:
            _LOGGER.warning("Upload rejected: %s", err)
            return web.json_response({"status": "error", "error": str(err)}, status=400)
        data["last"] = {**result, "received": dt_util.utcnow().isoformat()}
        await state.async_save(data["last"])
        async_dispatcher_send(hass, SIGNAL)
        return web.json_response(result)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    webhook_id = entry.data[CONF_WEBHOOK_ID]
    webhook.async_register(hass, DOMAIN, "Leaf Telemetry", webhook_id, handle,
                           local_only=False, allowed_methods=["POST"])

    base = "https://<o-teu-endereco>.ui.nabu.casa"
    if "cloud" in hass.config.components:
        from homeassistant.components import cloud
        try:
            base = cloud.async_remote_ui_url(hass)
        except cloud.CloudNotAvailable:
            pass
    persistent_notification.async_create(
        hass,
        "Endereço para o Atalho iOS (é secreto, não o partilhes):\n\n"
        f"`{base}{webhook.async_generate_path(webhook_id)}?name=NOME_DO_FICHEIRO`",
        "Leaf Telemetry", DOMAIN)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
