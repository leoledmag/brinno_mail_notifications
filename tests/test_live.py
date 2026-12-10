"""Live view camera and take-pictures button, against the fake server."""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from unittest.mock import patch

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.brinno_mail_notifications.const import (
    DOMAIN,
    FIREBASE_DATABASE_URL,
    FIREBASE_SIGN_IN_URL,
)

from .conftest import brinno_mail
from .fake_camserver import EMAIL, FakeCamServer
from .test_cloud import CAMERAS, LOGIN
from .test_init import setup_entry

PKG = "custom_components.brinno_mail_notifications"


@pytest.fixture
async def live_env(hass: HomeAssistant, socket_enabled, aioclient_mock, config_dir, fake_imap):
    server = FakeCamServer()
    await server.start()
    session = aiohttp.ClientSession()
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/userProfile/uid123.json",
        json={"email": "me@x.com", "emailForNotifications": EMAIL},
    )
    fake_imap.messages = {1: brinno_mail("20261209-202400")}
    with (
        patch(f"{PKG}.entity.async_get_clientsession", return_value=session),
        patch(f"{PKG}.camserver.camera_server_url", return_value=server.url),
        patch(f"{PKG}.live.STOP_GRACE_SECONDS", 0),
    ):
        entry = await setup_entry(hass, {"cloud_email": "me@x.com", "cloud_password": "pw"})
        yield entry, server
        await hass.config_entries.async_unload(entry.entry_id)
    await session.close()
    await server.close()


async def test_live_mjpeg(hass: HomeAssistant, live_env, hass_client) -> None:
    entry, server = live_env
    ent_reg = er.async_get(hass)
    live_id = ent_reg.async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    assert live_id
    assert hass.states.get(live_id).state == "idle"

    # A snapshot never wakes the camera: it shows the last visit GIF.
    client = await hass_client()
    resp = await client.get(f"/api/camera_proxy/{live_id}")
    assert resp.status == HTTPStatus.OK
    assert (await resp.read())[:3] == b"GIF"
    assert server.commands == []

    # Opening the MJPEG stream starts the live view.
    resp = await client.get(f"/api/camera_proxy_stream/{live_id}")
    assert resp.status == HTTPStatus.OK
    assert "multipart/x-mixed-replace" in resp.headers["Content-Type"]
    body = b""
    while body.count(b"--brinnoframe") < 3:
        body += await asyncio.wait_for(resp.content.readany(), 5)
    assert b"Content-Type: image/jpeg" in body and b"\xff\xd8" in body
    assert server.hello == ("AABBCCDDEEFF", EMAIL)
    assert hass.states.get(live_id).state == "streaming"
    resp.close()

    # When the viewer leaves the session is stopped.
    for _ in range(50):
        await asyncio.sleep(0.05)
        if 3 in server.commands:
            break
    await hass.async_block_till_done()
    assert 3 in server.commands
    assert hass.states.get(live_id).state == "idle"

    # The snapshot is now the last live frame (JPEG).
    resp = await client.get(f"/api/camera_proxy/{live_id}")
    assert (await resp.read())[:2] == b"\xff\xd8"


async def test_take_pictures_button(hass: HomeAssistant, live_env) -> None:
    entry, server = live_env
    ent_reg = er.async_get(hass)
    button_id = ent_reg.async_get_entity_id("button", DOMAIN, "AABBCCDDEEFF_take_pictures")
    await hass.services.async_call("button", "press", {"entity_id": button_id}, blocking=True)
    assert server.commands == [1, 6]


async def test_camera_offline(hass: HomeAssistant, live_env) -> None:
    from homeassistant.exceptions import HomeAssistantError

    entry, server = live_env
    server.offline = True
    button_id = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, "AABBCCDDEEFF_take_pictures"
    )
    with pytest.raises(HomeAssistantError, match="offline"):
        await hass.services.async_call("button", "press", {"entity_id": button_id}, blocking=True)
