"""Leaf Telemetry: receive Car Scanner CSV exports."""
import asyncio
import logging
from pathlib import Path
from urllib.parse import unquote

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
from .trips import import_file, import_pending, latest

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    state = Store(hass, 1, DOMAIN)
    data = hass.data[DOMAIN] = {"last": await state.async_load()}
    raw_dir = Path(hass.config.path(DOMAIN, "raw"))
    db = Path(hass.config.path(DOMAIN, "leaf.db"))
    lock = asyncio.Lock()
    data["trip"] = await hass.async_add_executor_job(latest, db)

    async def refresh_trip() -> None:
        data["trip"] = await hass.async_add_executor_job(latest, db)
        async_dispatcher_send(hass, SIGNAL)

    async def backfill() -> None:
        # Files received before this version, or before an interrupted import.
        try:
            async with lock:
                await hass.async_add_executor_job(import_pending, raw_dir, db)
        except Exception:
            _LOGGER.exception("Could not import stored files")
        await refresh_trip()

    async def handle(hass: HomeAssistant, webhook_id: str, request) -> web.Response:
        name = request.query.get("name") or request.headers.get("X-Filename", "")
        source = request.content
        if request.content_type.startswith("multipart/"):
            # iOS Shortcuts "Form" body: the file part carries its own name.
            try:
                reader = await request.multipart()
                while (source := await reader.next()) is not None:
                    if getattr(source, "filename", None):
                        break
            except (ValueError, AssertionError):
                source = None
            if source is None:
                return web.json_response({"status": "error", "error": "no file in form"}, status=400)
            name = unquote(source.filename)
        body = bytearray()
        read = source.read_chunk if hasattr(source, "read_chunk") else source.read
        while chunk := await read(65536):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                return web.json_response({"status": "error", "error": "file too large"}, status=413)
        try:
            async with lock:
                result = await hass.async_add_executor_job(store, bytes(body), name, raw_dir)
                saved = next(raw_dir.glob(f"*_{result['sha256']}.csv.gz"))
                trip = await hass.async_add_executor_job(import_file, saved, db)
        except InvalidFile as err:
            _LOGGER.warning("Upload rejected: %s", err)
            return web.json_response({"status": "error", "error": str(err)}, status=400)
        data["last"] = {**result, "received": dt_util.utcnow().isoformat()}
        await state.async_save(data["last"])
        await refresh_trip()
        brief = {k: v for k, v in trip.items() if k != "cells_mv"}
        return web.json_response({**result, "trip": brief})

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    webhook_id = entry.data[CONF_WEBHOOK_ID]
    webhook.async_register(hass, DOMAIN, "Leaf Telemetry", webhook_id, handle,
                           local_only=False, allowed_methods=["POST"])
    entry.async_create_background_task(hass, backfill(), f"{DOMAIN}_backfill")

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
        f"`{base}{webhook.async_generate_path(webhook_id)}`",
        "Leaf Telemetry", DOMAIN)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    webhook.async_unregister(hass, entry.data[CONF_WEBHOOK_ID])
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
