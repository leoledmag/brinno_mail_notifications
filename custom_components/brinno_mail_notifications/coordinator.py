"""Data update coordinators for Brinno Mail Notifications."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .cloud import BrinnoCamera, BrinnoDuoCloud, BrinnoError
from .const import (
    CLOUD_SCAN_INTERVAL,
    CONF_MAILBOX_NAME,
    DOMAIN,
    EVENT_VISIT,
    MAIL_SCAN_INTERVAL,
)
from .mail_handler import MailAuthError, MailError, MailHandler, Visit

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class MailData:
    """State shared by the mail entities."""

    last_visit: Visit | None = None
    new_visits: list[Visit] = field(default_factory=list)
    last_check: datetime | None = None


class BrinnoMailCoordinator(DataUpdateCoordinator[MailData]):
    """Poll the mailbox for new alert e-mails."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        handler: MailHandler,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} mail {entry.data[CONF_MAILBOX_NAME]}",
            update_interval=timedelta(seconds=MAIL_SCAN_INTERVAL),
        )
        self.handler = handler
        self.mailbox_name: str = entry.data[CONF_MAILBOX_NAME]
        self._last_visit: Visit | None = None

    async def _async_setup(self) -> None:
        """Show the last visit already on disk right after a restart."""
        self._last_visit = await self.hass.async_add_executor_job(
            self.handler.latest_visit_on_disk
        )

    async def _async_update_data(self) -> MailData:
        try:
            visits = await self.hass.async_add_executor_job(self.handler.check_mail)
        except MailAuthError as err:
            raise ConfigEntryAuthFailed(f"IMAP login rejected: {err}") from err
        except MailError as err:
            raise UpdateFailed(f"IMAP error: {err}") from err
        return self._publish(visits)

    def _publish(self, visits: list[Visit], fire_events: bool = True) -> MailData:
        if visits:
            self._last_visit = max(visits, key=lambda v: (v.date, v.uid))
            if fire_events:
                for visit in visits:
                    self.hass.bus.async_fire(
                        EVENT_VISIT,
                        {
                            "entry_id": self.config_entry.entry_id,
                            "mailbox_name": self.mailbox_name,
                            **visit.as_dict(),
                        },
                    )
        return MailData(
            last_visit=self._last_visit,
            new_visits=visits if fire_events else [],
            last_check=dt_util.utcnow(),
        )

    async def async_fetch_message(self, mail_uuid: str) -> None:
        """(Re)download one message by UID, as the v1 service did."""
        try:
            visits = await self.hass.async_add_executor_job(
                self.handler.check_mail, mail_uuid
            )
        except MailError as err:
            raise UpdateFailed(f"IMAP error: {err}") from err
        self.async_set_updated_data(self._publish(visits, fire_events=False))


class BrinnoCloudCoordinator(DataUpdateCoordinator[dict[str, BrinnoCamera]]):
    """Poll the Brinno DUO cloud for camera status."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: BrinnoDuoCloud,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} cloud {entry.data[CONF_MAILBOX_NAME]}",
            update_interval=timedelta(seconds=CLOUD_SCAN_INTERVAL),
        )
        self.client = client
        # E-mail the camera server expects in HELLO (the app's
        # "Notification email"); falls back to the account e-mail.
        self.notification_email: str | None = None

    async def _async_update_data(self) -> dict[str, BrinnoCamera]:
        try:
            cameras = await self.client.async_get_cameras()
            try:
                profile = await self.client.async_get_profile()
            except BrinnoError as err:
                _LOGGER.debug("Could not read the Brinno profile: %s", err)
            else:
                email = str(profile.get("emailForNotifications") or "").strip()
                self.notification_email = email or str(profile.get("email") or "") or None
        except BrinnoError as err:
            raise UpdateFailed(f"Brinno cloud: {err}") from err
        return cameras
