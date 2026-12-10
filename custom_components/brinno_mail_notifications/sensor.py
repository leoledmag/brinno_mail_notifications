"""Sensors for Brinno Mail Notifications."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .cloud import BrinnoCamera
from .const import CONF_MAILBOX_NAME
from .coordinator import BrinnoCloudCoordinator, BrinnoMailCoordinator
from .entity import BrinnoCloudEntity, BrinnoConfigEntry, BrinnoMailEntity


@dataclass(frozen=True, kw_only=True)
class BrinnoCloudSensorDescription(SensorEntityDescription):
    value_fn: Callable[[BrinnoCamera], Any]


CLOUD_SENSORS: tuple[BrinnoCloudSensorDescription, ...] = (
    BrinnoCloudSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda cam: cam.battery,
    ),
    BrinnoCloudSensorDescription(
        key="last_contact",
        translation_key="last_contact",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda cam: cam.last_contact,
    ),
    BrinnoCloudSensorDescription(
        key="firmware",
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda cam: cam.firmware,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrinnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        [LastVisitSensor(runtime.mail), LastCheckSensor(runtime.mail)]
    )

    cloud = runtime.cloud
    if cloud is None:
        return
    known: set[str] = set()

    @callback
    def _add_new_cameras() -> None:
        new = [cid for cid in (cloud.data or {}) if cid not in known]
        if not new:
            return
        known.update(new)
        async_add_entities(
            CloudSensor(cloud, cid, description)
            for cid in new
            for description in CLOUD_SENSORS
        )

    _add_new_cameras()
    entry.async_on_unload(cloud.async_add_listener(_add_new_cameras))


class LastVisitSensor(BrinnoMailEntity, SensorEntity):
    """Time of the last visit (replaces the v1 "Mail Checked" sensor)."""

    _attr_translation_key = "last_visit"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: BrinnoMailCoordinator) -> None:
        super().__init__(coordinator, "last_visit")
        # Unique ID kept from v1 so the entity is reused, not duplicated.
        mailbox = coordinator.config_entry.data[CONF_MAILBOX_NAME]
        self._attr_unique_id = f"brinno_mail_sensor_{mailbox}"

    @property
    def native_value(self) -> datetime | None:
        data = self.coordinator.data
        return data.last_visit.date if data and data.last_visit else None

    @property
    def available(self) -> bool:
        return self.native_value is not None or super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        if not data or not data.last_visit:
            return {}
        visit = data.last_visit
        return {
            "mail_uid": visit.uid,
            "subject": visit.subject,
            "pictures": len(visit.images),
            "gif": visit.gif,
            "mp4": visit.mp4,
        }


class LastCheckSensor(BrinnoMailEntity, SensorEntity):
    """When the mailbox was last checked successfully."""

    _attr_translation_key = "last_check"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: BrinnoMailCoordinator) -> None:
        super().__init__(coordinator, "last_check")

    @property
    def native_value(self) -> datetime | None:
        data = self.coordinator.data
        return data.last_check if data else None


class CloudSensor(BrinnoCloudEntity, SensorEntity):
    """Camera status reported by the Brinno cloud."""

    entity_description: BrinnoCloudSensorDescription

    def __init__(
        self,
        coordinator: BrinnoCloudCoordinator,
        camera_id: str,
        description: BrinnoCloudSensorDescription,
    ) -> None:
        super().__init__(coordinator, camera_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        camera = self.camera
        return self.entity_description.value_fn(camera) if camera else None
