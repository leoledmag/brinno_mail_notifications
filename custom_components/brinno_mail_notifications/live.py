"""Shared, on-demand live stream for one camera.

The camera runs on batteries, so the WebSocket session is only open while at
least one viewer is watching, and never longer than ``max_seconds`` in a row.
All viewers share one session; each gets the newest frame (old frames are
dropped for slow viewers).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time

from homeassistant.core import HomeAssistant

from .camserver import BrinnoCamServerClient, CamServerError

_LOGGER = logging.getLogger(__name__)

STOP_GRACE_SECONDS = 5


class LiveStream:
    """Fan-out of the live frames of one camera."""

    def __init__(
        self,
        hass: HomeAssistant,
        client_factory: Callable[[], BrinnoCamServerClient],
        max_seconds: int,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.hass = hass
        self._client_factory = client_factory
        self.max_seconds = max_seconds
        self.on_change = on_change
        self._viewers: set[asyncio.Queue[bytes | None]] = set()
        self._task: asyncio.Task | None = None
        self._stop_handle: asyncio.TimerHandle | None = None
        self.last_frame: bytes | None = None
        self.last_frame_time: float | None = None
        self.last_error: str | None = None
        self.frames = 0
        self.active = False  # a WebSocket session is running

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def subscribe(self) -> asyncio.Queue[bytes | None]:
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=1)
        self._viewers.add(queue)
        if self._stop_handle:
            self._stop_handle.cancel()
            self._stop_handle = None
        if not self.running:
            self.last_error = None
            self._task = self.hass.async_create_background_task(
                self._run(), "brinno live stream"
            )
        return queue

    def unsubscribe(self, queue: asyncio.Queue[bytes | None]) -> None:
        self._viewers.discard(queue)
        if not self._viewers and self.running and self._stop_handle is None:
            self._stop_handle = self.hass.loop.call_later(STOP_GRACE_SECONDS, self._stop_if_idle)

    def _stop_if_idle(self) -> None:
        self._stop_handle = None
        if not self._viewers:
            self.stop()

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    async def async_shutdown(self) -> None:
        if self._stop_handle:
            self._stop_handle.cancel()
            self._stop_handle = None
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def _publish(self, frame: bytes | None) -> None:
        for queue in list(self._viewers):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            queue.put_nowait(frame)

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    async def _run(self) -> None:
        started = time.monotonic()
        client = self._client_factory()
        self.active = True
        self._changed()
        try:
            async with client:
                async for frame in client.live_frames():
                    self.frames += 1
                    self.last_frame = frame
                    self.last_frame_time = time.time()
                    self._publish(frame)
                    if time.monotonic() - started > self.max_seconds:
                        _LOGGER.debug("Live view reached %s s, stopping", self.max_seconds)
                        break
        except CamServerError as err:
            self.last_error = str(err)
            _LOGGER.info("Live view of %s stopped: %s", client.camera_id, err)
        finally:
            self._publish(None)  # tell viewers the stream ended
            self._task = None
            self.active = False
            self._changed()
