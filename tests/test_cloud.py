"""Tests for the Brinno DUO cloud client (Firebase REST)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.brinno_mail_notifications.cloud import (
    BrinnoAuthError,
    BrinnoDuoCloud,
    parse_timestamp,
)
from custom_components.brinno_mail_notifications.const import (
    FIREBASE_DATABASE_URL,
    FIREBASE_REFRESH_URL,
    FIREBASE_SIGN_IN_URL,
)

LOGIN = {"idToken": "id1", "refreshToken": "r1", "localId": "uid123", "expiresIn": "3600"}
CAMERAS = {
    "AABBCCDDEEFF": {
        "cameraID": "AABBCCDDEEFF",
        "MAC": "aabbccddeeff",
        "cameraName": "Mirilla",
        "userUID": "uid123",
        "batteryPercent": "85",
        "firmwareRevision": "1.2.3",
        "dateOfLastContact": "Thu, 10 Dec 2026 00:54:00 GMT",
        "isConnected": True,
    }
}


async def test_login_and_cameras(hass, aioclient_mock):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    cameras = await client.async_get_cameras()
    cam = cameras["AABBCCDDEEFF"]
    assert cam.name == "Mirilla"
    assert cam.battery == 85
    assert cam.firmware == "1.2.3"
    assert cam.connected is True
    assert cam.last_contact == datetime(2026, 12, 10, 0, 54, tzinfo=UTC)
    # The query filters by the signed-in user, like the official app.
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["orderBy"] == '"userUID"'
    assert url.query["equalTo"] == '"uid123"'
    assert url.query["auth"] == "id1"


async def test_index_fallback(hass, aioclient_mock):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/cameras.json",
        status=400,
        json={"error": 'Index not defined, add ".indexOn": "userUID"'},
        params={"orderBy": '"userUID"', "equalTo": '"uid123"', "auth": "id1"},
    )
    other = {"X": {"cameraID": "X", "userUID": "someone-else"}}
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/cameras.json", json={**CAMERAS, **other}, params={"auth": "id1"}
    )
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    assert list(await client.async_get_cameras()) == ["AABBCCDDEEFF"]


async def test_bad_password(hass, aioclient_mock):
    aioclient_mock.post(
        FIREBASE_SIGN_IN_URL, status=400, json={"error": {"message": "INVALID_LOGIN_CREDENTIALS"}}
    )
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "bad")
    with pytest.raises(BrinnoAuthError):
        await client.async_login()


async def test_token_refresh(hass, aioclient_mock, freezer):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.post(
        FIREBASE_REFRESH_URL,
        json={"id_token": "id2", "refresh_token": "r2", "user_id": "uid123", "expires_in": "3600"},
    )
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    assert await client.async_ensure_token() == "id1"
    client._expires_at = 0  # force expiry
    assert await client.async_ensure_token() == "id2"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1765328040000, datetime(2025, 12, 10, 0, 54, tzinfo=UTC)),
        ("1765328040", datetime(2025, 12, 10, 0, 54, tzinfo=UTC)),
        ("2026/12/10 00:54:00", datetime(2026, 12, 10, 0, 54, tzinfo=UTC)),
        ("2026-12-10T00:54:00Z", datetime(2026, 12, 10, 0, 54, tzinfo=UTC)),
        ("?", None),
        ("", None),
    ],
)
def test_parse_timestamp(value, expected):
    assert parse_timestamp(value) == expected
