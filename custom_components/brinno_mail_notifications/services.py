"""Actions of Brinno Mail Notifications."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import ATTR_MAIL_UUID, CONF_MAILBOX_NAME, DOMAIN, SERVICE_CHECK_MAIL
from .entity import BrinnoConfigEntry

SERVICE_CHECK_MAIL_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Exclusive(ATTR_CONFIG_ENTRY_ID, "mailbox"): cv.string,
            vol.Exclusive(CONF_MAILBOX_NAME, "mailbox"): cv.string,
            vol.Optional(ATTR_MAIL_UUID): cv.string,
        }
    ),
    cv.has_at_least_one_key(ATTR_CONFIG_ENTRY_ID, CONF_MAILBOX_NAME),
)


def _get_entry(hass: HomeAssistant, call: ServiceCall) -> BrinnoConfigEntry:
    """Return the loaded entry the action targets."""
    if entry_id := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain != DOMAIN:
            entry = None
        wanted = entry_id
    else:
        wanted = call.data[CONF_MAILBOX_NAME]
        entry = next(
            (
                e
                for e in hass.config_entries.async_entries(DOMAIN)
                if e.data.get(CONF_MAILBOX_NAME) == wanted
            ),
            None,
        )
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_mailbox",
            translation_placeholders={"mailbox_name": wanted},
        )
    return entry


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions (once, for all entries)."""

    async def handle_check_mail(call: ServiceCall) -> None:
        coordinator = _get_entry(hass, call).runtime_data.mail
        if mail_uuid := call.data.get(ATTR_MAIL_UUID):
            await coordinator.async_fetch_message(mail_uuid)
        else:
            await coordinator.async_refresh()

    hass.services.async_register(
        DOMAIN, SERVICE_CHECK_MAIL, handle_check_mail, schema=SERVICE_CHECK_MAIL_SCHEMA
    )
