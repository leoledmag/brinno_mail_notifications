"""Camera entity showing the last visit as an animated GIF."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from aiohttp import web

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import CONF_MAILBOX_NAME
from .coordinator import BrinnoCloudCoordinator, BrinnoMailCoordinator
from .entity import (
    BrinnoCloudEntity,
    BrinnoConfigEntry,
    BrinnoMailEntity,
    get_live_stream,
)
from .live import LiveStream
from .stream_view import (
    SIGN_CHECK_INTERVAL,
    SIGN_LIFETIME,
    SIGN_REFRESH_BEFORE,
    SIGN_REFRESH_FORCE,
    feed_url,
    register_feed,
    unregister_feed,
)

MJPEG_BOUNDARY = "brinnoframe"
FRAME_WAIT_SECONDS = 40

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrinnoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities([BrinnoMailCamera(runtime.mail)])

    cloud = runtime.cloud
    if cloud is None:
        return
    known: set[str] = set()

    @callback
    def _add_new_cameras() -> None:
        new = [cid for cid in (cloud.data or {}) if cid not in known]
        if new:
            known.update(new)
            async_add_entities(
                BrinnoLiveCamera(
                    cloud, cid, get_live_stream(hass, entry, cid), runtime.mail
                )
                for cid in new
            )

    _add_new_cameras()
    entry.async_on_unload(cloud.async_add_listener(_add_new_cameras))


def _read(path: str) -> bytes | None:
    try:
        with open(path, "rb") as file:
            return file.read()
    except OSError as err:
        _LOGGER.debug("Cannot read %s: %s", path, err)
        return None


class BrinnoMailCamera(BrinnoMailEntity, Camera):
    """Last visit of the Brinno DUO (GIF built from the e-mailed pictures)."""

    _attr_name = None  # use the device name, as in v1 (camera.<mailbox>)
    _attr_brand = "Brinno"
    _attr_model = "SHC1000W"

    def __init__(self, coordinator: BrinnoMailCoordinator) -> None:
        BrinnoMailEntity.__init__(self, coordinator, "camera")
        Camera.__init__(self)
        # Unique ID kept from v1 so the existing entity and its history stay.
        self._attr_unique_id = coordinator.config_entry.data[CONF_MAILBOX_NAME]
        self.content_type = "image/gif"

    @property
    def _visit(self):
        return self.coordinator.data.last_visit if self.coordinator.data else None

    @property
    def available(self) -> bool:
        # Keep showing the last visit even if one mailbox check fails.
        return self._visit is not None or super().available

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        visit = self._visit
        if visit is None:
            return None
        if visit.gif and (data := await self.hass.async_add_executor_job(_read, visit.gif)):
            self.content_type = "image/gif"
            return data
        if visit.images:
            self.content_type = "image/jpeg"
            return await self.hass.async_add_executor_job(_read, visit.images[-1])
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        visit = self._visit
        if visit is None:
            return {}
        return {
            "last_visit": visit.date.isoformat(),
            "mail_uid": visit.uid,
            "gif": visit.gif,
            "mp4": visit.mp4,
            "images": visit.images,
        }

    def _handle_coordinator_update(self) -> None:
        if self.coordinator.data and self.coordinator.data.new_visits:
            # New picture: rotate the token so dashboards reload the image.
            self.async_update_token()
        super()._handle_coordinator_update()


class BrinnoLiveCamera(BrinnoCloudEntity, Camera):
    """Live view through the Brinno camera server (MJPEG, on demand).

    The WebSocket session only runs while someone is watching the MJPEG
    stream (more-info dialog, or a card with ``camera_view: live``). Still
    snapshots never wake the camera: they return the last live frame, or the
    last visit picture when there is none yet.
    """

    _attr_translation_key = "live"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self,
        coordinator: BrinnoCloudCoordinator,
        camera_id: str,
        live: LiveStream,
        mail: BrinnoMailCoordinator,
    ) -> None:
        BrinnoCloudEntity.__init__(self, coordinator, camera_id, "live")
        Camera.__init__(self)
        self._live = live
        self._mail = mail
        self.content_type = "image/jpeg"
        self._feed_id: str | None = None
        # When the signed URL last handed to the stream expires.
        self._source_expires: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._live.on_change = self._live_changed
        feed_id = register_feed(self.hass, self._live)
        self._feed_id = feed_id
        self.async_on_remove(lambda: unregister_feed(self.hass, feed_id))
        self.async_on_remove(self._clear_listener)
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_refresh_source, SIGN_CHECK_INTERVAL
            )
        )

    @callback
    def _clear_listener(self) -> None:
        self._live.on_change = None

    @callback
    def _live_changed(self) -> None:
        self._attr_is_streaming = self._live.active
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self.camera is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "live_frames": self._live.frames,
            "last_error": self._live.last_error,
            "max_seconds": self._live.max_seconds,
        }

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        if self._live.last_frame:
            self.content_type = "image/jpeg"
            return self._live.last_frame
        visit = self._mail.data.last_visit if self._mail.data else None
        if visit and visit.gif:
            data = await self.hass.async_add_executor_job(_read, visit.gif)
            if data:
                self.content_type = "image/gif"
                return data
        return None

    def _signed_source(self) -> str | None:
        if self._feed_id is None:
            return None
        self._source_expires = dt_util.utcnow() + SIGN_LIFETIME
        return feed_url(self.hass, self._feed_id, SIGN_LIFETIME)

    async def stream_source(self) -> str | None:
        """H.264 feed for HLS / Google Home (wakes the camera on demand).

        The URL is signed and expires; go2rtc asks for it again for each
        session, and the stream object kept by Home Assistant gets a new one
        from _async_refresh_source before it expires.
        """
        return self._signed_source()

    @callback
    def _async_refresh_source(self, _now: datetime | None = None) -> None:
        """Give the kept stream a new signed URL before the old one expires."""
        stream, expires = self.stream, self._source_expires
        if stream is None or expires is None:
            return
        left = expires - dt_util.utcnow()
        if left > SIGN_REFRESH_BEFORE:
            return
        if self._live.active and left > SIGN_REFRESH_FORCE:
            return  # replacing the source restarts the worker: wait until idle
        if (source := self._signed_source()) is not None:
            stream.update_source(source)

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        queue = self._live.subscribe()
        response = web.StreamResponse()
        response.content_type = "multipart/x-mixed-replace"
        response.headers["Content-Type"] = (
            f"multipart/x-mixed-replace;boundary={MJPEG_BOUNDARY}"
        )
        try:
            await response.prepare(request)
            while True:
                try:
                    frame = await asyncio.wait_for(queue.get(), FRAME_WAIT_SECONDS)
                except TimeoutError:
                    break
                if frame is None:
                    break
                await response.write(
                    f"--{MJPEG_BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                    f"Content-Length: {len(frame)}\r\n\r\n".encode()
                    + frame
                    + b"\r\n"
                )
        except ConnectionResetError:
            pass  # viewer went away
        finally:
            self._live.unsubscribe(queue)
        return response
