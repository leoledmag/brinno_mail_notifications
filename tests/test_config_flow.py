"""Tests for the config, reauth and options flows."""

from __future__ import annotations

from http import HTTPStatus

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.brinno_mail_notifications.const import (
    DEFAULT_SENDER_FILTER,
    DOMAIN,
    FIREBASE_DATABASE_URL,
    FIREBASE_SIGN_IN_URL,
)

from .test_cloud import CAMERAS, LOGIN
from .test_init import DATA, setup_entry


async def test_user_flow(hass: HomeAssistant, fake_imap) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    bad = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**DATA, "password": "wrong"}
    )
    assert bad["errors"] == {"base": "invalid_auth"}

    ok = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert ok["type"] is FlowResultType.CREATE_ENTRY
    assert ok["title"] == "Mirilla"
    assert ok["data"] == DATA


async def test_duplicate_name(hass: HomeAssistant, fake_imap) -> None:
    MockConfigEntry(domain=DOMAIN, title="Mirilla", data=DATA).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "name_exists"}


async def test_reauth(hass: HomeAssistant, config_dir, fake_imap) -> None:
    entry = await setup_entry(hass)
    result = await entry.start_reauth_flow(hass)
    fake_imap.password = "new-secret"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-secret"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new-secret"
    fake_imap.password = "secret"


async def test_options_with_cloud(
    hass: HomeAssistant, config_dir, fake_imap, aioclient_mock
) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    base = {
        "scan_interval": 20,
        "imap_folder": "INBOX",
        "sender_filter": DEFAULT_SENDER_FILTER,
        "subject_filter": "",
        "visitor_timeout": 30,
        "cloud_scan_interval": 300,
    }
    incomplete = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "cloud_email": "me@x.com", "cloud_password": ""}
    )
    assert incomplete["errors"] == {"base": "cloud_incomplete"}

    bad_folder = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "imap_folder": "Nope", "cloud_email": "", "cloud_password": ""}
    )
    assert bad_folder["errors"] == {"imap_folder": "invalid_folder"}

    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/userProfile/uid123.json", json={})
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "cloud_email": "me@x.com", "cloud_password": "pw"}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["scan_interval"] == 20
    assert entry.options["subject_filter"] == ""
    # Reloaded with the cloud: the battery sensor now exists.
    assert entry.runtime_data.cloud is not None
    assert entry.runtime_data.handler.subject_filter == ""


async def test_media_view_needs_auth(
    hass: HomeAssistant, config_dir, fake_imap, hass_client_no_auth
) -> None:
    from .conftest import brinno_mail

    fake_imap.messages = {1: brinno_mail("20261209-202400")}
    entry = await setup_entry(hass)
    client = await hass_client_no_auth()
    resp = await client.get(f"/api/{DOMAIN}/media/{entry.entry_id}/20261209-202400A.gif")
    assert resp.status == HTTPStatus.UNAUTHORIZED
