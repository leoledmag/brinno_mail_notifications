"""Client for the Brinno DUO "camera server" (live view over WebSocket).

Reverse engineered from the official app (module ``CamServerService``):

* The app opens a WebSocket to ``wss://phv-wss000.brinno.com:12318``, or to
  ``ws://<CSHostname>:12317`` when the camera record in the cloud has a
  ``CSHostname`` ending in ``.my.brinno.com`` (or ``.rumbledev.com``); any
  other ``CSHostname`` means ``ws://10178.cs.my.brinno.com:12317``.
* Every request starts with a little-endian uint32 ``uid = (now_ms << 5) | cmd``.
* Every answer ends with two little-endian uint32: ``status`` and ``uid``.
  ``status == 0`` and a payload means "stream data" (one JPEG per message for
  the live view); ``status == 0`` without payload means "done"; anything else
  is an error ("Camera may be offline").
* Command 1 (HELLO) carries the camera ID (MAC, upper case, 33 bytes) and the
  notification e-mail of the account (40 bytes), both NUL padded.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import logging
import struct
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

DEFAULT_WSS_URL = "wss://phv-wss000.brinno.com:12318"
PHV_SERVER_HOSTNAME = "10178.cs.my.brinno.com"
WS_PORT = 12317

SIZEOF_CAMERAID = 33
SIZEOF_EMAIL_ADDRESS = 40
PHV_MAX_PATH_LEN = 128

CMD_HELLO = 1
CMD_START_LIVE_STREAM = 2
CMD_STOP_LIVE_STREAM = 3
CMD_GET_DIR_LIST = 4
CMD_GET_FILE = 5
CMD_TAKE_PICTURE_SEQUENCE = 6
CMD_GET_DEVICE_STATUS = 7
CMD_REBOOT_DEVICE = 31

HELLO_TIMEOUT = 15
STREAM_FRAME_TIMEOUT = 30  # the app restarts this timer on every frame
TAKE_PICTURE_TIMEOUT = 30
DIR_LIST_TIMEOUT = 30
GET_FILE_TIMEOUT = 60
CONNECT_TIMEOUT = 15


class CamServerError(Exception):
    """Error talking to the camera server."""


class CamServerOffline(CamServerError):
    """The server answered with an error status (camera asleep/offline)."""


def camera_server_url(cs_hostname: str | None) -> str:
    """Same URL selection as ``CamServerService.openCamera`` in the app."""
    if cs_hostname and len(cs_hostname) > 14:
        tail = cs_hostname[-14:].upper()
        host = cs_hostname if tail in (".RUMBLEDEV.COM", ".MY.BRINNO.COM") else PHV_SERVER_HOSTNAME
        return f"ws://{host}:{WS_PORT}"
    return DEFAULT_WSS_URL


def _field(value: str, size: int) -> bytes:
    """NUL padded field; the last byte is always NUL (like the app)."""
    raw = value.encode("latin-1", errors="replace")[: size - 1]
    return raw + b"\x00" * (size - len(raw))


def _new_uid(cmd: int) -> int:
    # JavaScript: c = Date.now(); c <<= 5; c |= cmd  (32-bit arithmetic)
    return (((int(time.time() * 1000) & 0xFFFFFFFF) << 5) | cmd) & 0xFFFFFFFF


class BrinnoCamServerClient:
    """One WebSocket session with the camera server for one camera."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        camera_id: str,
        email: str,
        cs_hostname: str | None = None,
        url: str | None = None,
    ) -> None:
        self._session = session
        self.camera_id = camera_id.upper()
        self.email = email or ""
        self.url = url or camera_server_url(cs_hostname)
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def __aenter__(self) -> BrinnoCamServerClient:
        await self.async_open()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.async_close()

    # ------------------------------------------------------------------
    async def async_open(self) -> None:
        """Connect and send HELLO for the camera."""
        await self.async_close()
        try:
            self._ws = await asyncio.wait_for(
                self._session.ws_connect(
                    self.url, autoping=True, max_msg_size=8 * 1024 * 1024
                ),
                CONNECT_TIMEOUT,
            )
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise CamServerError(f"Cannot connect to {self.url}: {err}") from err
        body = _field(self.camera_id, SIZEOF_CAMERAID) + _field(self.email, SIZEOF_EMAIL_ADDRESS)
        uid = await self._send(CMD_HELLO, body)
        await self._wait_done(uid, HELLO_TIMEOUT)
        _LOGGER.debug("Camera server session open for %s via %s", self.camera_id, self.url)

    async def async_close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None and not ws.closed:
            try:
                await ws.close()
            except (aiohttp.ClientError, OSError):
                pass

    # ------------------------------------------------------------------
    async def _send(self, cmd: int, body: bytes = b"", uid: int | None = None) -> int:
        if not self.connected:
            raise CamServerError("Socket not ready")
        uid = _new_uid(cmd) if uid is None else uid
        assert self._ws is not None
        try:
            await self._ws.send_bytes(struct.pack("<I", uid) + body)
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as err:
            raise CamServerError(f"Send failed: {err}") from err
        return uid

    async def _receive(self, uid: int, wait: float) -> bytes | None:
        """Next answer for ``uid``: payload bytes, or None when done."""
        assert self._ws is not None
        deadline = asyncio.get_running_loop().time() + wait
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise CamServerError("Operation timed out")
            try:
                msg = await self._ws.receive(timeout=remaining)
            except TimeoutError as err:
                raise CamServerError("Operation timed out") from err
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING):
                raise CamServerError("Connection closed by the server")
            if msg.type is aiohttp.WSMsgType.ERROR:
                raise CamServerError(f"WebSocket error: {self._ws.exception()}")
            if msg.type is not aiohttp.WSMsgType.BINARY:
                continue
            data: bytes = msg.data
            if len(data) < 8:
                continue
            status, answer_uid = struct.unpack_from("<II", data, len(data) - 8)
            if answer_uid != uid:
                continue  # answer to an older command
            if status != 0:
                raise CamServerOffline(f"Err #{status}; camera may be offline")
            payload = data[:-8]
            return payload or None

    async def _wait_done(self, uid: int, wait: float) -> bytes | None:
        """Wait for the final answer of a non-stream command."""
        return await self._receive(uid, wait)

    async def _stream(self, uid: int, wait: float) -> AsyncIterator[bytes]:
        while True:
            payload = await self._receive(uid, wait)
            if payload is None:
                return
            yield payload

    async def _stop_stream(self) -> None:
        if self.connected:
            try:
                # The app uses uid = (0xFFFFFFFF << 5) | STOP when cancelling.
                await self._send(CMD_STOP_LIVE_STREAM, uid=((0xFFFFFFFF << 5) | CMD_STOP_LIVE_STREAM) & 0xFFFFFFFF)
            except CamServerError:
                pass

    # ------------------------------------------------------------------
    async def live_frames(self) -> AsyncIterator[bytes]:
        """Yield JPEG frames until the caller stops iterating."""
        async with self._lock:
            uid = await self._send(CMD_START_LIVE_STREAM)
            try:
                async for frame in self._stream(uid, STREAM_FRAME_TIMEOUT):
                    yield frame
            finally:
                await self._stop_stream()

    async def take_picture_sequence(self) -> None:
        """Ask the camera to take a picture sequence (like the app's Capture)."""
        async with self._lock:
            uid = await self._send(CMD_TAKE_PICTURE_SEQUENCE, b"\x00" * 4)
            await self._wait_done(uid, TAKE_PICTURE_TIMEOUT)

    async def get_dir_list(self) -> dict[str, Any]:
        """Return the SD card index: ``{"dirListV2": {"days": [...]}}``."""
        async with self._lock:
            body = b"\x01" + _field("/", PHV_MAX_PATH_LEN + 1)
            uid = await self._send(CMD_GET_DIR_LIST, body)
            payload = await self._wait_done(uid, DIR_LIST_TIMEOUT)
        if not payload:
            return {"dirListV2": {"days": []}}
        try:
            return json.loads(payload.decode("utf-8", errors="replace").strip("\x00 \r\n"))
        except ValueError as err:
            raise CamServerError(f"Invalid directory list: {err}") from err

    async def get_capture_sequence(self, dname: int, fname: int) -> list[bytes]:
        """Download the pictures of one event stored on the SD card."""
        async with self._lock:
            body = struct.pack("<III", int(dname) & 0xFFFFFFFF, (int(fname) << 5) & 0xFFFFFFFF, 255)
            uid = await self._send(CMD_GET_FILE, body)
            return [frame async for frame in self._stream(uid, GET_FILE_TIMEOUT)]
