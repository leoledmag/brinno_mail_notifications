"""Tests for the Brinno DUO cloud client (Firebase REST)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.brinno_mail_notifications.cloud import (
    BrinnoApiError,
    BrinnoAuthError,
    BrinnoConnectionError,
    BrinnoDuoCloud,
    BrinnoError,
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


BAD_LOGIN = {"error": {"message": "INVALID_LOGIN_CREDENTIALS"}}


async def test_rejected_password_is_not_sent_again(hass, aioclient_mock):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, status=400, json=BAD_LOGIN)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "old")
    with pytest.raises(BrinnoAuthError):
        await client.async_get_cameras()
    assert aioclient_mock.call_count == 1
    # Later polls fail at once, without resubmitting the old password.
    with pytest.raises(BrinnoAuthError):
        await client.async_get_cameras()
    with pytest.raises(BrinnoAuthError):
        await client.async_login()
    assert aioclient_mock.call_count == 1


async def test_refresh_and_password_rejected(hass, aioclient_mock):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    await client.async_login()

    aioclient_mock.clear_requests()
    aioclient_mock.post(FIREBASE_REFRESH_URL, status=400, json={"error": {"message": "TOKEN_EXPIRED"}})
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, status=400, json=BAD_LOGIN)
    client._expires_at = 0  # force expiry
    with pytest.raises(BrinnoAuthError):
        await client.async_ensure_token()
    # One refresh, then one sign-in with the stored password.
    assert aioclient_mock.call_count == 2


async def test_revoked_token_is_renewed_not_reauth(hass, aioclient_mock):
    """A 401 from the database means a stale token, not a wrong password."""
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.post(
        FIREBASE_REFRESH_URL,
        json={"id_token": "id2", "refresh_token": "r2", "user_id": "uid123", "expires_in": "3600"},
    )
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/cameras.json",
        status=401,
        json={"error": "Auth token is expired"},
        params={"orderBy": '"userUID"', "equalTo": '"uid123"', "auth": "id1"},
    )
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    assert list(await client.async_get_cameras()) == ["AABBCCDDEEFF"]
    _, url, _, _ = aioclient_mock.mock_calls[-1]
    assert url.query["auth"] == "id2"


async def test_token_rejected_twice_is_not_auth_error(hass, aioclient_mock):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.post(
        FIREBASE_REFRESH_URL,
        json={"id_token": "id2", "refresh_token": "r2", "user_id": "uid123", "expires_in": "3600"},
    )
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/cameras.json", status=401, json={"error": "Unauthorized"}
    )
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    with pytest.raises(BrinnoApiError):
        await client.async_get_cameras()


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"status": 429, "json": {"error": {"message": "RESOURCE_EXHAUSTED"}}}, BrinnoApiError),
        (
            {
                "status": 400,
                "json": {
                    "error": {
                        "message": "TOO_MANY_ATTEMPTS_TRY_LATER : Access to this account "
                        "has been temporarily disabled due to many failed login attempts."
                    }
                },
            },
            BrinnoApiError,
        ),
        ({"status": 503, "text": "<html>Service Unavailable</html>"}, BrinnoApiError),
        # A server error is never a rejected password, whatever its message.
        ({"status": 500, "json": {"error": {"message": "INVALID_PASSWORD"}}}, BrinnoApiError),
        ({"exc": TimeoutError()}, BrinnoConnectionError),
    ],
    ids=["http-429", "too-many-attempts", "http-503", "http-500-auth-text", "timeout"],
)
async def test_transient_errors_are_not_rejected_password(
    hass, aioclient_mock, response, error
):
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, **response)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    with pytest.raises(error) as excinfo:
        await client.async_get_cameras()
    assert not isinstance(excinfo.value, BrinnoAuthError)

    # The password is still tried on the next poll, and works once Firebase
    # answers normally again.
    aioclient_mock.clear_requests()
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    assert list(await client.async_get_cameras()) == ["AABBCCDDEEFF"]


@pytest.mark.parametrize(
    "response",
    [
        {"status": 429, "json": {"error": {"message": "TOO_MANY_ATTEMPTS_TRY_LATER"}}},
        {"status": 503, "json": {"error": {"message": "UNAVAILABLE"}}},
        {"exc": TimeoutError()},
    ],
    ids=["http-429", "http-503", "timeout"],
)
async def test_transient_refresh_errors_keep_password(hass, aioclient_mock, response):
    """A failed token refresh does not fall back to, or flag, the password."""
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    client = BrinnoDuoCloud(async_get_clientsession(hass), "me@x.com", "pw")
    await client.async_login()
    aioclient_mock.clear_requests()
    aioclient_mock.post(FIREBASE_REFRESH_URL, **response)
    client._expires_at = 0
    with pytest.raises(BrinnoError) as excinfo:
        await client.async_ensure_token()
    assert not isinstance(excinfo.value, BrinnoAuthError)
    assert aioclient_mock.call_count == 1  # no sign-in attempt
    assert not client._credentials_rejected
