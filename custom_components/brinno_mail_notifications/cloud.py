"""Client for the Brinno DUO cloud (Firebase Auth + Realtime Database).

Reverse engineered from the official Android app (com.brinno.shc1000w,
a Capacitor/Angular app):

* Users sign in with e-mail and password through Firebase Auth.
* ``/userProfile/{uid}`` holds ``email``, ``emailForNotifications``,
  ``fcmNotificationID``, ``notificationsEnabled`` ("Y"/"N"), ``dateCreated``
  and ``dateModified``.
* ``/cameras/{MAC}`` holds one record per camera: ``cameraID`` (= MAC, upper
  case), ``MAC``, ``cameraName``, ``userUID``, ``batteryPercent``,
  ``firmwareRevision``, ``dateOfLastContact`` and ``isConnected``. The app
  reads them with ``orderByChild("userUID").equalTo(uid)``.

The cloud stores no pictures: they only arrive by e-mail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import json
import logging
import re
import time
from typing import Any

import aiohttp

from .const import (
    FIREBASE_API_KEY,
    FIREBASE_DATABASE_URL,
    FIREBASE_REFRESH_URL,
    FIREBASE_SIGN_IN_URL,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)

# Firebase Auth error codes that mean "the credentials are wrong / revoked".
_AUTH_ERROR_CODES = (
    "EMAIL_NOT_FOUND",
    "INVALID_PASSWORD",
    "INVALID_LOGIN_CREDENTIALS",
    "INVALID_EMAIL",
    "USER_DISABLED",
    "USER_NOT_FOUND",
    "TOKEN_EXPIRED",
    "INVALID_REFRESH_TOKEN",
    "INVALID_ID_TOKEN",
    "MISSING_PASSWORD",
)


class BrinnoError(Exception):
    """Base error for the Brinno DUO cloud."""


class BrinnoAuthError(BrinnoError):
    """Credentials rejected by Firebase Auth."""


class BrinnoConnectionError(BrinnoError):
    """The cloud could not be reached."""


class BrinnoApiError(BrinnoError):
    """Unexpected answer from the cloud."""


class _TokenRejected(BrinnoError):
    """The database refused the ID token (handled inside the client)."""


def _parse_battery(value: Any) -> int | None:
    """Return the battery level as an int percentage, or None when unknown."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, min(100, int(value)))
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    if not match:
        return None
    return max(0, min(100, int(float(match.group()))))


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("true", "y", "yes", "1", "on", "connected"):
        return True
    if text in ("false", "n", "no", "0", "off", "disconnected"):
        return False
    return None


def parse_timestamp(value: Any) -> datetime | None:
    """Parse the different date formats the cloud may contain."""
    if value in (None, "", "?"):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(seconds, UTC)
    text = str(value).strip()
    if re.fullmatch(r"\d{9,13}", text):
        return parse_timestamp(int(text))
    # RFC 2822 / JavaScript Date.toUTCString(): "Thu, 10 Dec 2026 00:54:00 GMT"
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        parsed = None
    if parsed is None:
        normalized = text.replace("/", "-").replace("Z", "+00:00")
        for candidate in (normalized, normalized.replace(" ", "T", 1)):
            try:
                parsed = datetime.fromisoformat(candidate)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


@dataclass(slots=True)
class BrinnoCamera:
    """A camera record from ``/cameras``."""

    camera_id: str
    name: str
    mac: str | None
    battery: int | None
    firmware: str | None
    last_contact: datetime | None
    connected: bool | None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def cs_hostname(self) -> str | None:
        """Camera server assigned to the camera (used for the live view)."""
        value = self.raw.get("CSHostname")
        return str(value) if value else None

    @classmethod
    def from_record(cls, key: str, record: dict[str, Any]) -> BrinnoCamera:
        camera_id = str(record.get("cameraID") or record.get("MAC") or key).upper()
        firmware = record.get("firmwareRevision")
        if firmware in ("", "?"):
            firmware = None
        return cls(
            camera_id=camera_id,
            name=str(record.get("cameraName") or camera_id),
            mac=str(record["MAC"]).upper() if record.get("MAC") else None,
            battery=_parse_battery(record.get("batteryPercent")),
            firmware=str(firmware) if firmware is not None else None,
            last_contact=parse_timestamp(record.get("dateOfLastContact")),
            connected=_parse_bool(record.get("isConnected")),
            raw=dict(record),
        )


class BrinnoDuoCloud:
    """Minimal async client for the Brinno DUO Firebase backend."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._refresh_token: str | None = None
        self._id_token: str | None = None
        self._expires_at = 0.0
        self.user_uid: str | None = None
        # Set once Firebase rejects the password: it is never sent again, so
        # the account is not locked out; a new client is built after reauth.
        self._credentials_rejected = False

    @property
    def account_email(self) -> str:
        return self._email

    async def _post(self, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with self._session.post(
                url, timeout=REQUEST_TIMEOUT, **kwargs
            ) as resp:
                status = resp.status
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise BrinnoConnectionError(str(err)) from err
        except ValueError as err:
            raise BrinnoApiError("Invalid JSON from Firebase Auth") from err
        if status >= 400:
            message = ""
            if isinstance(data, dict):
                error = data.get("error")
                message = (
                    error.get("message", "") if isinstance(error, dict) else str(error)
                )
            # Only a 4xx answer naming one of the credential codes means the
            # password was rejected. Rate limits (429, or 400 with
            # TOO_MANY_ATTEMPTS_TRY_LATER) and server errors are transient:
            # the same password is tried again on the next poll.
            code = message.split(":", 1)[0].strip()
            if 400 <= status < 500 and status != 429 and code in _AUTH_ERROR_CODES:
                raise BrinnoAuthError(message)
            raise BrinnoApiError(f"HTTP {status}: {message or data}")
        if not isinstance(data, dict):
            raise BrinnoApiError("Unexpected answer from Firebase Auth")
        return data

    async def async_login(self) -> str:
        """Sign in with e-mail and password. Returns the Firebase user UID.

        Raises BrinnoAuthError without contacting Firebase once the stored
        password has been rejected.
        """
        if self._credentials_rejected:
            raise BrinnoAuthError("Stored Brinno password was rejected")
        try:
            data = await self._post(
                FIREBASE_SIGN_IN_URL,
                params={"key": FIREBASE_API_KEY},
                json={
                    "email": self._email,
                    "password": self._password,
                    "returnSecureToken": True,
                },
            )
        except BrinnoAuthError:
            self._credentials_rejected = True
            self._id_token = self._refresh_token = None
            raise
        self._store_tokens(
            data.get("idToken"),
            data.get("refreshToken"),
            data.get("localId"),
            data.get("expiresIn"),
        )
        assert self.user_uid is not None
        return self.user_uid

    async def _async_refresh(self) -> None:
        data = await self._post(
            FIREBASE_REFRESH_URL,
            params={"key": FIREBASE_API_KEY},
            data={"grant_type": "refresh_token", "refresh_token": self._refresh_token},
        )
        self._store_tokens(
            data.get("id_token"),
            data.get("refresh_token"),
            data.get("user_id"),
            data.get("expires_in"),
        )

    def _store_tokens(
        self,
        id_token: str | None,
        refresh_token: str | None,
        uid: str | None,
        expires_in: Any,
    ) -> None:
        if not id_token or not uid:
            raise BrinnoApiError("Firebase Auth answer without token")
        self._id_token = id_token
        self._refresh_token = refresh_token or self._refresh_token
        self.user_uid = uid
        try:
            lifetime = int(expires_in)
        except (TypeError, ValueError):
            lifetime = 3600
        # Renew five minutes before expiry.
        self._expires_at = time.monotonic() + max(60, lifetime - 300)

    async def async_ensure_token(self) -> str:
        """Return a valid ID token, refreshing or signing in again if needed."""
        if self._id_token and time.monotonic() < self._expires_at:
            return self._id_token
        if self._refresh_token:
            try:
                await self._async_refresh()
            except BrinnoAuthError:
                _LOGGER.debug("Refresh token rejected, signing in again")
                self._refresh_token = None
            else:
                assert self._id_token is not None
                return self._id_token
        await self.async_login()
        assert self._id_token is not None
        return self._id_token

    async def _get_json(self, path: str, params: dict[str, str] | None = None) -> Any:
        try:
            return await self._get_json_once(path, params)
        except _TokenRejected:
            # The ID token was revoked before it expired: get a new one (by
            # refresh token or password) and try once more. Only a rejected
            # password is an authentication failure.
            self._id_token = None
            try:
                return await self._get_json_once(path, params)
            except _TokenRejected as err:
                raise BrinnoApiError(f"Fresh token rejected on {path}: {err}") from err

    async def _get_json_once(
        self, path: str, params: dict[str, str] | None = None
    ) -> Any:
        token = await self.async_ensure_token()
        query = {"auth": token, **(params or {})}
        url = f"{FIREBASE_DATABASE_URL}{path}.json"
        try:
            async with self._session.get(
                url, params=query, timeout=REQUEST_TIMEOUT
            ) as resp:
                status = resp.status
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise BrinnoConnectionError(str(err)) from err
        except ValueError as err:
            raise BrinnoApiError(f"Invalid JSON from {path}") from err
        if status in (401, 403):
            # Token revoked or rules changed; force a new sign-in next time.
            self._id_token = None
            message = data.get("error") if isinstance(data, dict) else data
            if status == 401:
                raise _TokenRejected(str(message))
            raise BrinnoApiError(f"Permission denied on {path}: {message}")
        if status >= 400:
            message = data.get("error") if isinstance(data, dict) else data
            raise BrinnoApiError(f"HTTP {status} on {path}: {message}")
        return data

    async def async_get_cameras(self) -> dict[str, BrinnoCamera]:
        """Return the cameras that belong to the signed-in user, keyed by ID."""
        await self.async_ensure_token()
        uid = self.user_uid
        try:
            data = await self._get_json(
                "/cameras",
                {"orderBy": json.dumps("userUID"), "equalTo": json.dumps(uid)},
            )
        except BrinnoApiError as err:
            if "index" not in str(err).lower():
                raise
            # No ".indexOn" for userUID: read the node and filter locally.
            _LOGGER.debug("Query by userUID not indexed, filtering locally")
            data = await self._get_json("/cameras")
            if isinstance(data, dict):
                data = {
                    key: value
                    for key, value in data.items()
                    if isinstance(value, dict)
                    and uid in (value.get("userUID"), value.get("UserUID"))
                }
        cameras: dict[str, BrinnoCamera] = {}
        if isinstance(data, dict):
            for key, record in data.items():
                if isinstance(record, dict):
                    camera = BrinnoCamera.from_record(key, record)
                    cameras[camera.camera_id] = camera
        return cameras

    async def async_get_profile(self) -> dict[str, Any]:
        """Return the user profile record."""
        await self.async_ensure_token()
        data = await self._get_json(f"/userProfile/{self.user_uid}")
        return data if isinstance(data, dict) else {}
