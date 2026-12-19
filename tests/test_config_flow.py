"""Tests for the config, reauth and options flows."""

from __future__ import annotations

from http import HTTPStatus
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.brinno_mail_notifications.cloud import (
    BrinnoAuthError,
    BrinnoError,
)
from custom_components.brinno_mail_notifications.const import (
    DEFAULT_SENDER_FILTER,
    DOMAIN,
    FIREBASE_DATABASE_URL,
    FIREBASE_SIGN_IN_URL,
)
from custom_components.brinno_mail_notifications.mail_handler import MailError

from .test_cloud import CAMERAS, LOGIN
from .test_init import DATA, setup_entry

TEST_CONNECTION = (
    "custom_components.brinno_mail_notifications.mail_handler.MailHandler.test_connection"
)
CLOUD_LOGIN = (
    "custom_components.brinno_mail_notifications.cloud.BrinnoDuoCloud.async_login"
)

OPTIONS = {
    "imap_folder": "INBOX",
    "sender_filter": DEFAULT_SENDER_FILTER,
    "subject_filter": "",
    "visitor_timeout": 30,
    "live_max_seconds": 60,
    "cloud_email": "",
    "cloud_password": "",
}


async def _start_user_flow(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_user_flow(hass: HomeAssistant, fake_imap) -> None:
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Mirilla"
    assert result["data"] == DATA
    assert result["result"].unique_id == "me@example.com"


@pytest.mark.parametrize(
    ("patch_kwargs", "data", "error"),
    [
        ({}, {**DATA, "password": "wrong"}, "invalid_auth"),
        ({"side_effect": MailError("timeout")}, DATA, "cannot_connect"),
        ({"side_effect": RuntimeError("boom")}, DATA, "unknown"),
    ],
)
async def test_user_flow_errors_recover(
    hass: HomeAssistant, fake_imap, patch_kwargs, data, error
) -> None:
    result = await _start_user_flow(hass)
    if patch_kwargs:
        with patch(TEST_CONNECTION, **patch_kwargs):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], data
            )
    else:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    # Fix the cause: the flow finishes.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "me@example.com"


async def test_user_flow_invalid_folder(hass: HomeAssistant, fake_imap) -> None:
    fake_imap.folders = {"Brinno"}
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "invalid_folder"}

    fake_imap.folders = {"INBOX"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(hass: HomeAssistant, fake_imap) -> None:
    MockConfigEntry(
        domain=DOMAIN, title="Mirilla", data=DATA, unique_id="me@example.com"
    ).add_to_hass(hass)
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**DATA, "mailbox_name": "Other", "email": " ME@example.com "},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_duplicate_name(hass: HomeAssistant, fake_imap) -> None:
    MockConfigEntry(
        domain=DOMAIN, title="Mirilla", data=DATA, unique_id="me@example.com"
    ).add_to_hass(hass)
    other = {**DATA, "email": "other@example.com"}
    result = await _start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], other)
    assert result["errors"] == {"base": "name_exists"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**other, "mailbox_name": "Garage"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "other@example.com"


async def test_reauth(hass: HomeAssistant, config_dir, fake_imap) -> None:
    entry = await setup_entry(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    fake_imap.password = "new-secret"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-secret"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new-secret"
    fake_imap.password = "secret"


async def test_options(hass: HomeAssistant, config_dir, fake_imap) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS, "imap_folder": "Nope"}
    )
    assert result["errors"] == {"imap_folder": "invalid_folder"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS, "imap_folder": " Brinno "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["imap_folder"] == "Brinno"
    assert entry.options["visitor_timeout"] == 30
    assert entry.runtime_data.handler.folder == "Brinno"
    assert entry.runtime_data.cloud is None


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (BrinnoAuthError("bad password"), "cloud_invalid_auth"),
        (BrinnoError("offline"), "cloud_cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_options_cloud_errors_recover(
    hass: HomeAssistant, config_dir, fake_imap, aioclient_mock, side_effect, error
) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    cloud = {**OPTIONS, "cloud_email": "me@x.com", "cloud_password": "pw"}

    with patch(CLOUD_LOGIN, side_effect=side_effect):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], cloud
        )
    assert result["errors"] == {"base": error}

    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/userProfile/uid123.json", json={})
    result = await hass.config_entries.options.async_configure(result["flow_id"], cloud)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.cloud is not None


async def test_options_cloud_incomplete(
    hass: HomeAssistant, config_dir, fake_imap
) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS, "cloud_email": "me@x.com"}
    )
    assert result["errors"] == {"base": "cloud_incomplete"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_media_view_needs_auth(
    hass: HomeAssistant, config_dir, fake_imap, hass_client_no_auth
) -> None:
    from .conftest import brinno_mail

    fake_imap.messages = {1: brinno_mail("20261209-202400")}
    entry = await setup_entry(hass)
    client = await hass_client_no_auth()
    resp = await client.get(f"/api/{DOMAIN}/media/{entry.entry_id}/20261209-202400A.gif")
    assert resp.status == HTTPStatus.UNAUTHORIZED


async def test_reauth_cloud(
    hass: HomeAssistant, config_dir, fake_imap, aioclient_mock
) -> None:
    """A rejected Brinno password asks for the Brinno password, not IMAP's."""
    aioclient_mock.post(
        FIREBASE_SIGN_IN_URL,
        status=400,
        json={"error": {"message": "INVALID_LOGIN_CREDENTIALS"}},
    )
    options = {**OPTIONS, "cloud_email": "me@x.com", "cloud_password": "old"}
    entry = MockConfigEntry(
        domain=DOMAIN, title="Mirilla", data=DATA, options=options, minor_version=2
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR

    flow = next(
        f
        for f in hass.config_entries.flow.async_progress()
        if f["context"]["source"] == "reauth"
    )
    assert flow["step_id"] == "reauth_cloud"

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"cloud_password": "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cloud_invalid_auth"}

    with patch(CLOUD_LOGIN, side_effect=BrinnoError("offline")):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"cloud_password": "new"}
        )
    assert result["errors"] == {"base": "cloud_cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/userProfile/uid123.json", json={})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"cloud_password": "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.options["cloud_password"] == "new"
    assert entry.data["password"] == DATA["password"]  # IMAP untouched
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.runtime_data.cloud.last_update_success


async def test_reauth_imap_first_when_both_rejected(
    hass: HomeAssistant, config_dir, fake_imap
) -> None:
    from custom_components.brinno_mail_notifications.coordinator import (
        REAUTH_CLOUD,
        REAUTH_IMAP,
        async_record_auth_failure,
    )

    options = {**OPTIONS, "cloud_email": "me@x.com", "cloud_password": "old"}
    entry = MockConfigEntry(domain=DOMAIN, title="Mirilla", data=DATA, options=options)
    entry.add_to_hass(hass)
    async_record_auth_failure(hass, entry, REAUTH_CLOUD)
    async_record_auth_failure(hass, entry, REAUTH_IMAP)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
