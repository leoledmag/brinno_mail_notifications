"""Diagnostics for Brinno Mail Notifications."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_CLOUD_EMAIL, CONF_CLOUD_PASSWORD, CONF_EMAIL, CONF_PASSWORD
from .entity import BrinnoConfigEntry

TO_REDACT = {
    CONF_PASSWORD,
    CONF_EMAIL,
    CONF_CLOUD_EMAIL,
    CONF_CLOUD_PASSWORD,
    "userUID",
    "UserUID",
    "MAC",
    "cameraID",
    "camera_id",
    "mac",
    "raw",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BrinnoConfigEntry
) -> dict[str, Any]:
    runtime = entry.runtime_data
    mail = runtime.mail.data
    cloud: dict[str, Any] | None = None
    if runtime.cloud is not None:
        cloud = {
            "last_update_success": runtime.cloud.last_update_success,
            "cameras": [
                async_redact_data({**asdict(cam), "raw_keys": sorted(cam.raw)}, TO_REDACT)
                for cam in (runtime.cloud.data or {}).values()
            ],
        }
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "mail": {
            "last_update_success": runtime.mail.last_update_success,
            "last_check": mail.last_check.isoformat() if mail and mail.last_check else None,
            "last_visit": mail.last_visit.as_dict() if mail and mail.last_visit else None,
        },
        "cloud": cloud,
    }
