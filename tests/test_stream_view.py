"""H.264 MPEG-TS feed of the live view (HLS / Google Home support)."""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from urllib.parse import urlsplit

from homeassistant.components.camera import CameraEntityFeature, async_get_stream_source
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.brinno_mail_notifications.const import DOMAIN

from .test_live import live_env  # noqa: F401


async def test_live_camera_supports_stream(hass: HomeAssistant, live_env) -> None:  # noqa: F811
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    features = hass.states.get(live_id).attributes["supported_features"]
    assert features & CameraEntityFeature.STREAM

    source = await async_get_stream_source(hass, live_id)
    assert source.startswith("http://127.0.0.1:")
    assert f"/api/{DOMAIN}/live_ts/" in source


async def test_live_ts_feed(
    hass: HomeAssistant, live_env, hass_client_no_auth  # noqa: F811
) -> None:
    entry, server = live_env
    live_id = er.async_get(hass).async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    path = urlsplit(await async_get_stream_source(hass, live_id)).path
    client = await hass_client_no_auth()

    # An unknown feed id is refused without waking the camera.
    resp = await client.get(f"/api/{DOMAIN}/live_ts/not-a-feed")
    assert resp.status == HTTPStatus.GONE
    assert server.commands == []

    # The real feed starts the live view and serves MPEG-TS (0x47 sync bytes).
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
