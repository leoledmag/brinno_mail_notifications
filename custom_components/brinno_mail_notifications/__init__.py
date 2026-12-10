"""Brinno Mail Notifications (Brinno DUO SHC1000W) for Home Assistant."""

from __future__ import annotations

import logging
import os

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .cloud import BrinnoDuoCloud
from .const import (
    ATTR_MAIL_UUID,
    CONF_CLOUD_EMAIL,
    CONF_CLOUD_PASSWORD,
    CONF_CLOUD_SCAN_INTERVAL,
    CONF_DELETE_AFTER_DOWNLOAD,
    CONF_EMAIL,
    CONF_IMAP_FOLDER,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_MAILBOX_NAME,
    CONF_MARK_AS_READ,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SENDER_FILTER,
    CONF_SUBJECT_FILTER,
    CONF_USE_SSL,
    DEFAULT_CLOUD_SCAN_INTERVAL,
    DEFAULT_IMAP_FOLDER,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SENDER_FILTER,
    DEFAULT_SUBJECT_FILTER,
    DOMAIN,
    MEDIA_FOLDER,
    SERVICE_CHECK_MAIL,
)
from .coordinator import BrinnoCloudCoordinator, BrinnoMailCoordinator
from .entity import BrinnoConfigEntry, BrinnoRuntimeData
from .http import BrinnoMediaView
from .mail_handler import MailHandler

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_CHECK_MAIL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_MAILBOX_NAME): cv.string,
        vol.Optional(ATTR_MAIL_UUID): cv.string,
    }
)


def build_mail_handler(hass: HomeAssistant, entry: BrinnoConfigEntry) -> MailHandler:
    """Create the IMAP handler from the entry data and options."""
    data, options = entry.data, entry.options
    return MailHandler(
        imap_server=data[CONF_IMAP_SERVER],
        imap_port=data.get(CONF_IMAP_PORT, 993),
        use_ssl=data.get(CONF_USE_SSL, True),
        email_address=data[CONF_EMAIL],
        password=data[CONF_PASSWORD],
        mailbox_name=data[CONF_MAILBOX_NAME],
        mark_as_read=data.get(CONF_MARK_AS_READ, False),
        delete_after_download=data.get(CONF_DELETE_AFTER_DOWNLOAD, False),
        media_path=hass.config.path(MEDIA_FOLDER),
        folder=options.get(CONF_IMAP_FOLDER, DEFAULT_IMAP_FOLDER),
        sender_filter=options.get(CONF_SENDER_FILTER, DEFAULT_SENDER_FILTER),
        subject_filter=options.get(CONF_SUBJECT_FILTER, DEFAULT_SUBJECT_FILTER),
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the service and the media view (once for all entries)."""
    hass.http.register_view(BrinnoMediaView(hass))

    async def handle_check_mail(call: ServiceCall) -> None:
        mailbox_name = call.data[CONF_MAILBOX_NAME]
        entry = next(
            (
                e
                for e in hass.config_entries.async_entries(DOMAIN)
                if e.data.get(CONF_MAILBOX_NAME) == mailbox_name
            ),
            None,
        )
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_mailbox",
                translation_placeholders={"mailbox_name": mailbox_name},
            )
        coordinator = entry.runtime_data.mail
        if mail_uuid := call.data.get(ATTR_MAIL_UUID):
            await coordinator.async_fetch_message(mail_uuid)
        else:
            await coordinator.async_refresh()

    hass.services.async_register(
        DOMAIN, SERVICE_CHECK_MAIL, handle_check_mail, schema=SERVICE_CHECK_MAIL_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BrinnoConfigEntry) -> bool:
    """Set up one mailbox (and, optionally, the Brinno cloud account)."""
    handler = build_mail_handler(hass, entry)
    await hass.async_add_executor_job(
        lambda: os.makedirs(handler.image_dir, exist_ok=True)
    )

    mail = BrinnoMailCoordinator(
        hass,
        entry,
        handler,
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
    )
    await mail.async_config_entry_first_refresh()

    cloud: BrinnoCloudCoordinator | None = None
    if entry.options.get(CONF_CLOUD_EMAIL) and entry.options.get(CONF_CLOUD_PASSWORD):
        client = BrinnoDuoCloud(
            async_get_clientsession(hass),
            entry.options[CONF_CLOUD_EMAIL],
            entry.options[CONF_CLOUD_PASSWORD],
        )
        cloud = BrinnoCloudCoordinator(
            hass,
            entry,
            client,
            entry.options.get(CONF_CLOUD_SCAN_INTERVAL, DEFAULT_CLOUD_SCAN_INTERVAL),
        )
        # The cloud is optional: a failure here must not block the mailbox.
        await cloud.async_refresh()
        if not cloud.last_update_success:
            _LOGGER.warning(
                "Brinno cloud not reachable for %s; camera status will appear "
                "once it answers",
                entry.title,
            )

    entry.runtime_data = BrinnoRuntimeData(handler=handler, mail=mail, cloud=cloud)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_update))
    return True


async def _async_reload_on_update(hass: HomeAssistant, entry: BrinnoConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BrinnoConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
