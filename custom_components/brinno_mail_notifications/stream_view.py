"""H.264 MPEG-TS feed of the live view, so Home Assistant can stream it (HLS).

Home Assistant's stream component (used by Google Home / Chromecast / Nest Hub)
needs an H.264 source. The Brinno live view is a sequence of JPEG frames, so
this view pipes those frames through ffmpeg and serves MPEG-TS on a private
local URL that only the camera entity knows (random id, new on every restart).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from typing import TYPE_CHECKING

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN

if TYPE_CHECKING:
    from .live import LiveStream

_LOGGER = logging.getLogger(__name__)

LIVE_TS_URL = f"/api/{DOMAIN}/live_ts/{{feed_id}}"
DATA_LIVE_FEEDS = f"{DOMAIN}_live_feeds"
FRAME_WAIT_SECONDS = 40
CHUNK_SIZE = 65536


def register_feed(hass: HomeAssistant, live: LiveStream) -> str:
    """Register a live stream and return its private feed id."""
    feed_id = secrets.token_urlsafe(24)
    hass.data.setdefault(DATA_LIVE_FEEDS, {})[feed_id] = live
    _LOGGER.debug("Registered live TS feed %s...", feed_id[:6])
    return feed_id


def unregister_feed(hass: HomeAssistant, feed_id: str) -> None:
    """Forget a feed."""
    _LOGGER.debug("Unregistered live TS feed %s...", feed_id[:6])
    hass.data.get(DATA_LIVE_FEEDS, {}).pop(feed_id, None)


def feed_url(hass: HomeAssistant, feed_id: str) -> str:
    """Local URL of a feed, reachable by the stream worker and go2rtc."""
    api = hass.config.api
    scheme = "https" if api is not None and api.use_ssl else "http"
    port = api.port if api is not None else 8123
    return f"{scheme}://127.0.0.1:{port}" + LIVE_TS_URL.format(feed_id=feed_id)


def _find_ffmpeg(hass: HomeAssistant) -> str:
    """Prefer imageio-ffmpeg (static build with libx264), else HA's ffmpeg."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        pass
    try:
        from homeassistant.components.ffmpeg import get_ffmpeg_manager

        return get_ffmpeg_manager(hass).binary
    except Exception:  # noqa: BLE001
        return "ffmpeg"


class BrinnoLiveTsView(HomeAssistantView):
    """Serve /api/brinno_mail_notifications/live_ts/<feed_id> as MPEG-TS."""

    url = LIVE_TS_URL
    name = f"api:{DOMAIN}:live_ts"
    requires_auth = False  # the random feed id is the secret

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._ffmpeg: str | None = None

    async def get(self, request: web.Request, feed_id: str) -> web.StreamResponse:
        feeds = self.hass.data.get(DATA_LIVE_FEEDS, {})
        live = feeds.get(feed_id)
        _LOGGER.debug("Live TS request for %s... (known feeds: %d)", feed_id[:6], len(feeds))
        if live is None:
            return web.Response(status=410, text="unknown feed")
        if self._ffmpeg is None:
            self._ffmpeg = await self.hass.async_add_executor_job(_find_ffmpeg, self.hass)

        proc = await asyncio.create_subprocess_exec(
            self._ffmpeg,
            "-hide_banner", "-loglevel", "error",
            "-probesize", "32", "-analyzeduration", "0",
            "-fflags", "nobuffer",
            "-f", "image2pipe", "-c:v", "mjpeg",
            "-use_wallclock_as_timestamps", "1",
            "-i", "pipe:0",
            "-an",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-force_key_frames", "expr:gte(t,n_forced*1)",
            "-flush_packets", "1", "-muxdelay", "0",
            "-f", "mpegts", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        queue = live.subscribe()
        _LOGGER.debug("Live TS ffmpeg started: %s", self._ffmpeg)

        async def _pump_frames() -> None:
            try:
                while True:
                    try:
                        frame = await asyncio.wait_for(queue.get(), FRAME_WAIT_SECONDS)
                    except TimeoutError:
                        break
                    if frame is None:
                        break
                    proc.stdin.write(frame)
                    await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with contextlib.suppress(Exception):
                    proc.stdin.close()

        pump = self.hass.async_create_background_task(
            _pump_frames(), "brinno live ts pump"
        )
        response = web.StreamResponse()
        response.content_type = "video/mp2t"
        sent = 0
        try:
            await response.prepare(request)
            while True:
                chunk = await proc.stdout.read(CHUNK_SIZE)
                if not chunk:
                    break
                sent += len(chunk)
                await response.write(chunk)
        except ConnectionResetError:
            pass  # stream worker / go2rtc went away
        finally:
            pump.cancel()
            live.unsubscribe(queue)
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            err = b""
            with contextlib.suppress(Exception):
                err = await asyncio.wait_for(proc.stderr.read(), 2)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
            if sent == 0 and err:
                _LOGGER.warning(
                    "Brinno live TS feed ended without video: %s",
                    err.decode(errors="replace").strip()[-500:],
                )
        return response
