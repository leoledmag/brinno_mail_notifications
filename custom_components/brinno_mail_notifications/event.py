"""Event entity fired for every new visit."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import EVENT_TYPE_VISIT
from .coordinator import BrinnoMailCoordinator
from .entity import BrinnoConfigEntry, BrinnoMailEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrinnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([VisitEvent(entry.runtime_data.mail)])


class VisitEvent(BrinnoMailEntity, EventEntity):
    """Fires ``visit`` with the paths of the pictures, GIF and MP4."""

    _attr_translation_key = "visit"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = [EVENT_TYPE_VISIT]

    def __init__(self, coordinator: BrinnoMailCoordinator) -> None:
        super().__init__(coordinator, "visit")

    @property
    def available(self) -> bool:
        return True

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        if data and data.new_visits:
            for visit in sorted(data.new_visits, key=lambda v: (v.date, v.uid)):
                self._trigger_event(EVENT_TYPE_VISIT, visit.as_dict())
        super()._handle_coordinator_update()
