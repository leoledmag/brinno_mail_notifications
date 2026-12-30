"""H.264 MPEG-TS feed of the live view (HLS / Google Home support)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

from homeassistant.components.camera import CameraEntityFeature, async_get_stream_source
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.brinno_mail_notifications.const import DOMAIN
from custom_components.brinno_mail_notifications.stream_view import (
    SIGN_CHECK_INTERVAL,
    feed_url,
)

from .test_live import live_env  # noqa: F401


async def test_live_camera_supports_stream(hass: HomeAssistant, live_env) -> None:  # noqa: F811
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    features = hass.states.get(live_id).attributes["supported_features"]
    assert features & CameraEntityFeature.STREAM

    source = await async_get_stream_source(hass, live_id)
    assert source.startswith("http://127.0.0.1:")
    assert f"/api/{DOMAIN}/live_ts/" in source
    assert "authSig" in parse_qs(urlsplit(source).query)


def _path(url: str) -> str:
    """Path and query of a feed URL, for the test client."""
    parts = urlsplit(url)
    return f"{parts.path}?{parts.query}" if parts.query else parts.path


async def test_live_ts_feed_requires_auth(
    hass: HomeAssistant, live_env, hass_client_no_auth  # noqa: F811
) -> None:
    """Without a valid signature the feed is refused and the camera sleeps."""
    entry, server = live_env
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    source = await async_get_stream_source(hass, live_id)
    path = urlsplit(source).path
    feed_id = path.rsplit("/", 1)[1]
    client = await hass_client_no_auth()

    # The feed id alone is no longer enough.
    resp = await client.get(path)
    assert resp.status == HTTPStatus.UNAUTHORIZED
    # A tampered, expired or other-path signature is refused too.
    resp = await client.get(_path(source)[:-3] + "xyz")
    assert resp.status == HTTPStatus.UNAUTHORIZED
    resp = await client.get(_path(feed_url(hass, feed_id, timedelta(seconds=-10))))
    assert resp.status == HTTPStatus.UNAUTHORIZED
    other = async_sign_path(
        hass, f"/api/{DOMAIN}/live_ts/other", timedelta(minutes=5), use_content_user=True
    )
    resp = await client.get(f"{path}?{urlsplit(other).query}")
    assert resp.status == HTTPStatus.UNAUTHORIZED
    assert server.commands == []
    assert server.hello is None

    # A signed URL for a feed that does not exist is refused without waking it.
    resp = await client.get(_path(feed_url(hass, "not-a-feed")))
    assert resp.status == HTTPStatus.GONE
    assert server.hello is None


async def test_stream_source_is_refreshed_before_expiry(
    hass: HomeAssistant, live_env, freezer  # noqa: F811
) -> None:
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    camera = get_camera_from_entity_id(hass, live_id)
    first = await camera.stream_source()
    camera.stream = stream = MagicMock()

    # Plenty of time left: the stream keeps its URL.
    camera._async_refresh_source()
    stream.update_source.assert_not_called()

    # Less than an hour left while someone is watching: wait, do not restart.
    camera._source_expires = dt_util.utcnow() + timedelta(minutes=30)
    camera._live.active = True
    camera._async_refresh_source()
    stream.update_source.assert_not_called()

    # Nobody watching: a new signed URL is handed to the stream.
    freezer.tick(timedelta(minutes=1))
    camera._live.active = False
    camera._async_refresh_source()
    stream.update_source.assert_called_once()
    new = stream.update_source.call_args.args[0]
    assert urlsplit(new).path == urlsplit(first).path
    assert new != first
    assert camera._source_expires > dt_util.utcnow() + timedelta(hours=1)

    # Close to expiry, the URL is replaced even while watching.
    stream.update_source.reset_mock()
    camera._source_expires = dt_util.utcnow() + timedelta(minutes=5)
    camera._live.active = True
    camera._async_refresh_source()
    stream.update_source.assert_called_once()
    camera._live.active = False
    camera.stream = None
    # Checked often enough to never miss the forced refresh window.
    assert SIGN_CHECK_INTERVAL < timedelta(minutes=10)


async def test_live_ts_feed(
    hass: HomeAssistant, live_env, hass_client_no_auth  # noqa: F811
) -> None:
    entry, server = live_env
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    path = _path(await async_get_stream_source(hass, live_id))
    client = await hass_client_no_auth()

    # The real feed, with its signed URL, starts the live view and serves MPEG-TS (0x47 sync bytes).
    resp = await client.get(path)
    assert resp.status == HTTPStatus.OK
    assert resp.headers["Content-Type"].startswith("video/mp2t")
    body = b""
    while len(body) < 188 * 4:
        body += await asyncio.wait_for(resp.content.readany(), 15)
    assert body[0] == 0x47 and body[188] == 0x47
    assert server.hello is not None
    resp.close()

    # When the stream worker leaves, the live view stops.
    for _ in range(100):
        await asyncio.sleep(0.05)
        if 3 in server.commands:
            break
    await hass.async_block_till_done()
    assert 3 in server.commands
