"""Base entities for Brinno Mail Notifications."""

from __future__ import annotations

from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .camserver import BrinnoCamServerClient
from .cloud import BrinnoCamera
from .const import (
    CONF_LIVE_MAX_SECONDS,
    CONF_MAILBOX_NAME,
    DEFAULT_LIVE_MAX_SECONDS,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .coordinator import BrinnoCloudCoordinator, BrinnoMailCoordinator
from .live import LiveStream
from .mail_handler import MailHandler


@dataclass(slots=True)
class BrinnoRuntimeData:
    """Objects kept for the lifetime of a config entry."""

    handler: MailHandler
    mail: BrinnoMailCoordinator
    cloud: BrinnoCloudCoordinator | None
    live: dict[str, LiveStream] = field(default_factory=dict)


type BrinnoConfigEntry = ConfigEntry[BrinnoRuntimeData]


def camserver_client(
    hass: HomeAssistant, cloud: BrinnoCloudCoordinator, camera_id: str
) -> BrinnoCamServerClient:
    """Client for the camera server, built from the latest cloud data."""
    camera = (cloud.data or {}).get(camera_id)
    return BrinnoCamServerClient(
        async_get_clientsession(hass),
        camera_id,
        cloud.notification_email or cloud.client.account_email,
        camera.cs_hostname if camera else None,
    )


def get_live_stream(
    hass: HomeAssistant, entry: BrinnoConfigEntry, camera_id: str
) -> LiveStream:
    """Return (creating it once) the shared live stream of a camera."""
    runtime = entry.runtime_data
    if camera_id not in runtime.live:
        assert runtime.cloud is not None
        cloud = runtime.cloud
        stream = LiveStream(
            hass,
            lambda: camserver_client(hass, cloud, camera_id),
            entry.options.get(CONF_LIVE_MAX_SECONDS, DEFAULT_LIVE_MAX_SECONDS),
        )
        runtime.live[camera_id] = stream
        entry.async_on_unload(stream.async_shutdown)
    return runtime.live[camera_id]


def mailbox_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Device that groups everything of one mailbox (one door camera)."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.data[CONF_MAILBOX_NAME],
        manufacturer=MANUFACTURER,
        model=MODEL,
    )


def camera_device_info(
    entry: ConfigEntry, coordinator: BrinnoCloudCoordinator, camera: BrinnoCamera
) -> DeviceInfo:
    """Device for a camera reported by the cloud.

    With a single camera on the account (the usual case) its data is merged
    into the mailbox device, so everything shows up in one place.
    """
    connections = {(CONNECTION_NETWORK_MAC, camera.mac.lower())} if camera.mac else set()
    if len(coordinator.data or {}) <= 1:
        info = mailbox_device_info(entry)
        info["connections"] = connections
        if camera.firmware:
            info["sw_version"] = camera.firmware
        return info
    return DeviceInfo(
        identifiers={(DOMAIN, camera.camera_id)},
        connections=connections,
        name=camera.name,
        manufacturer=MANUFACTURER,
        model=MODEL,
        sw_version=camera.firmware,
        via_device=(DOMAIN, entry.entry_id),
    )


class BrinnoMailEntity(CoordinatorEntity[BrinnoMailCoordinator]):
    """Entity fed by the mailbox."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BrinnoMailCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = mailbox_device_info(entry)


class BrinnoCloudEntity(CoordinatorEntity[BrinnoCloudCoordinator]):
    """Entity fed by the Brinno cloud for one camera."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: BrinnoCloudCoordinator, camera_id: str, key: str
    ) -> None:
        super().__init__(coordinator)
        self.camera_id = camera_id
        self._attr_unique_id = f"{camera_id}_{key}"
        self._attr_device_info = camera_device_info(
            coordinator.config_entry, coordinator, coordinator.data[camera_id]
        )

    @property
    def camera(self) -> BrinnoCamera | None:
        return (self.coordinator.data or {}).get(self.camera_id)

    @property
    def available(self) -> bool:
        return super().available and self.camera is not None
