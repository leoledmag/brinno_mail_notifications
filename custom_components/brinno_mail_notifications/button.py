"""Button to make the camera take a picture sequence (the app's Capture)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .camserver import CamServerError
from .coordinator import BrinnoCloudCoordinator
from .entity import BrinnoCloudEntity, BrinnoConfigEntry, camserver_client


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrinnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    cloud = entry.runtime_data.cloud
    if cloud is None:
        return
    known: set[str] = set()

    @callback
    def _add_new_cameras() -> None:
        new = [cid for cid in (cloud.data or {}) if cid not in known]
        if new:
            known.update(new)
            async_add_entities(TakePicturesButton(cloud, cid) for cid in new)

    _add_new_cameras()
    entry.async_on_unload(cloud.async_add_listener(_add_new_cameras))


class TakePicturesButton(BrinnoCloudEntity, ButtonEntity):
    """Ask the camera to take a picture sequence."""

    _attr_translation_key = "take_pictures"

    def __init__(self, coordinator: BrinnoCloudCoordinator, camera_id: str) -> None:
        super().__init__(coordinator, camera_id, "take_pictures")

    async def async_press(self) -> None:
        client = camserver_client(self.hass, self.coordinator, self.camera_id)
        try:
            async with client:
                await client.take_picture_sequence()
        except CamServerError as err:
            raise HomeAssistantError(f"Brinno camera: {err}") from err
        # The pictures normally arrive by e-mail shortly after.
        mail = self.coordinator.config_entry.runtime_data.mail
        await mail.async_request_refresh()
