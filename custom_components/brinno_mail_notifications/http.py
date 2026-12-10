"""Authenticated HTTP view that serves the GIF/MP4/JPEG files of a mailbox."""

from __future__ import annotations

import os
import re

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import DOMAIN, MEDIA_VIEW_URL

VALID_NAME = re.compile(r"^[A-Za-z0-9._-]+\.(gif|mp4|jpe?g|png)$", re.IGNORECASE)


def media_file_path(hass: HomeAssistant, entry_id: str, filename: str) -> str | None:
    """Return the absolute path of a media file, or None if not allowed."""
    if not VALID_NAME.match(filename):
        return None
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        return None
    handler = entry.runtime_data.handler
    folder = handler.image_dir if filename.lower().endswith((".jpg", ".jpeg", ".png")) else handler.media_path
    path = os.path.join(folder, filename)
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(folder):
        return None
    return path


class BrinnoMediaView(HomeAssistantView):
    """Serve /api/brinno_mail_notifications/media/<entry_id>/<file>."""

    url = MEDIA_VIEW_URL + "/{entry_id}/{filename}"
    name = f"api:{DOMAIN}:media"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, filename: str) -> web.StreamResponse:
        path = media_file_path(self.hass, entry_id, filename)
        if path is None or not await self.hass.async_add_executor_job(os.path.isfile, path):
            raise web.HTTPNotFound
        return web.FileResponse(path)
