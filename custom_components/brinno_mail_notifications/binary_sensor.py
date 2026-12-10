"""Binary sensors for Brinno Mail Notifications."""

from __future__ import annotations


from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import CONF_VISITOR_TIMEOUT, DEFAULT_VISITOR_TIMEOUT
from .coordinator import BrinnoCloudCoordinator, BrinnoMailCoordinator
from .entity import BrinnoCloudEntity, BrinnoConfigEntry, BrinnoMailEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrinnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    timeout = entry.options.get(CONF_VISITOR_TIMEOUT, DEFAULT_VISITOR_TIMEOUT)
    async_add_entities([VisitorBinarySensor(runtime.mail, timeout)])

    cloud = runtime.cloud
    if cloud is None:
        return
    known: set[str] = set()

    @callback
    def _add_new_cameras() -> None:
        new = [cid for cid in (cloud.data or {}) if cid not in known]
        if new:
            known.update(new)
            async_add_entities(ConnectedBinarySensor(cloud, cid) for cid in new)

    _add_new_cameras()
    entry.async_on_unload(cloud.async_add_listener(_add_new_cameras))


class VisitorBinarySensor(BrinnoMailEntity, BinarySensorEntity):
    """On for a while after each new visit e-mail."""

    _attr_translation_key = "visitor"
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY

    def __init__(self, coordinator: BrinnoMailCoordinator, timeout: int) -> None:
        super().__init__(coordinator, "visitor")
        self._timeout = timeout
        self._attr_is_on = False
        self._cancel_off: CALLBACK_TYPE | None = None

    @property
    def available(self) -> bool:
        return True  # "no visitor" is still true when one check fails

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        if data and data.new_visits:
            self._attr_is_on = True
            if self._cancel_off:
                self._cancel_off()
            self._cancel_off = async_call_later(self.hass, self._timeout, self._turn_off)
        super()._handle_coordinator_update()

    @callback
    def _turn_off(self, _now) -> None:
        self._cancel_off = None
        self._attr_is_on = False
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._cancel_off:
            self._cancel_off()
            self._cancel_off = None


class ConnectedBinarySensor(BrinnoCloudEntity, BinarySensorEntity):
    """Connection flag reported by the Brinno cloud."""

    _attr_translation_key = "connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BrinnoCloudCoordinator, camera_id: str) -> None:
        super().__init__(coordinator, camera_id, "connected")

    @property
    def is_on(self) -> bool | None:
        camera = self.camera
        return camera.connected if camera else None
