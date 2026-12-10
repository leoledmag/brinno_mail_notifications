"""Tests for the camera server client (live view protocol)."""

from __future__ import annotations

import asyncio

import aiohttp
import pytest

from homeassistant.core import HomeAssistant

from custom_components.brinno_mail_notifications.camserver import (
    DEFAULT_WSS_URL,
    BrinnoCamServerClient,
    CamServerOffline,
    camera_server_url,
)

from .fake_camserver import CAMERA_ID, EMAIL, FakeCamServer


@pytest.fixture
async def camserver(socket_enabled):
    server = FakeCamServer()
    await server.start()
    yield server
    await server.close()


def test_url_selection() -> None:
    assert camera_server_url(None) == DEFAULT_WSS_URL
    assert camera_server_url("") == DEFAULT_WSS_URL
    assert camera_server_url("abc123.cs.my.brinno.com") == "ws://abc123.cs.my.brinno.com:12317"
    assert camera_server_url("x.dev.RUMBLEDEV.COM") == "ws://x.dev.RUMBLEDEV.COM:12317"
    assert camera_server_url("some.other-host.net") == "ws://10178.cs.my.brinno.com:12317"


async def test_live_stream(hass: HomeAssistant, camserver) -> None:
    async with aiohttp.ClientSession() as session:
        client = BrinnoCamServerClient(session, CAMERA_ID.lower(), EMAIL, url=camserver.url)
        async with client:
            assert camserver.hello == (CAMERA_ID, EMAIL)
            frames = []
            async for frame in client.live_frames():
                frames.append(frame)
                if len(frames) == 5:
                    break
            assert all(f[:2] == b"\xff\xd8" for f in frames)  # JPEG, trailer stripped
            assert all(f[-2:] == b"\xff\xd9" for f in frames)
            await asyncio.sleep(0.05)
            assert camserver.commands[:3] == [1, 2, 3]  # hello, start, stop

            listing = await client.get_dir_list()
            day = listing["dirListV2"]["days"][0]
            pictures = await client.get_capture_sequence(day["dname"], day["events"][0]["fname"])
            assert len(pictures) == 3
            await client.take_picture_sequence()
            assert camserver.commands[-1] == 6


async def test_offline(hass: HomeAssistant, camserver) -> None:
    camserver.offline = True
    async with aiohttp.ClientSession() as session:
        client = BrinnoCamServerClient(session, CAMERA_ID, EMAIL, url=camserver.url)
        with pytest.raises(CamServerOffline):
            await client.async_open()
        await client.async_close()
