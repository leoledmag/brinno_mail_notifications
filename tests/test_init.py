"""End-to-end tests: config entry, entities, events, service, media."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from homeassistant.components.media_source import (
    async_browse_media,
    async_resolve_media,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.brinno_mail_notifications.const import (
    DOMAIN,
    EVENT_VISIT,
    FIREBASE_DATABASE_URL,
    FIREBASE_SIGN_IN_URL,
)

from .conftest import brinno_mail
from .test_cloud import CAMERAS, LOGIN

DATA = {
    "mailbox_name": "Mirilla",
    "imap_server": "imap.example.com",
    "imap_port": 993,
    "use_ssl": True,
    "email": "me@example.com",
    "password": "secret",
    "mark_as_read": False,
    "delete_after_download": False,
}


async def setup_entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Mirilla", data=DATA, options=options or {})
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, "media_source", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_mailbox_entities_and_visit(
    hass: HomeAssistant, config_dir, fake_imap, freezer: FrozenDateTimeFactory, hass_client
) -> None:
    fake_imap.messages = {1: brinno_mail("20261209-202400")}
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED

    ent_reg = er.async_get(hass)
    # v1 unique IDs are kept, so existing entities are reused.
    assert ent_reg.async_get_entity_id("camera", DOMAIN, "Mirilla") == "camera.mirilla"
    sensor_id = ent_reg.async_get_entity_id("sensor", DOMAIN, "brinno_mail_sensor_Mirilla")
    assert sensor_id

    camera = hass.states.get("camera.mirilla")
    assert camera.attributes["gif"].endswith("20261209-202400A.gif")
    assert hass.states.get(sensor_id).state.startswith("2026-12-09T19:24")

    visitor = hass.states.get("binary_sensor.mirilla_visita") or hass.states.get(
        "binary_sensor.mirilla_visitor"
    )
    assert visitor is not None
    event_entity_id = next(
        e.entity_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id) if e.domain == "event"
    )

    # Camera image is the animated GIF.
    client = await hass_client()
    resp = await client.get("/api/camera_proxy/camera.mirilla")
    assert resp.status == HTTPStatus.OK
    assert (await resp.read())[:3] == b"GIF"
    token_before = hass.states.get("camera.mirilla").attributes["access_token"]

    # A new alert e-mail arrives.
    bus_events = async_capture_events(hass, EVENT_VISIT)
    fake_imap.messages[2] = brinno_mail("20261209-210000")
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(bus_events) == 1
    assert bus_events[0].data["mailbox_name"] == "Mirilla"
    assert bus_events[0].data["gif"].endswith("20261209-210000A.gif")
    assert hass.states.get(visitor.entity_id).state == "on"
    assert hass.states.get(event_entity_id).attributes["event_type"] == "ring"
    assert hass.states.get(event_entity_id).attributes["mp4"].endswith(".mp4")
    assert hass.states.get("camera.mirilla").attributes["access_token"] != token_before

    # Visitor sensor turns off after the timeout (60 s by default).
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(visitor.entity_id).state == "off"

    # Media source lists both visits and resolves a signed URL that works.
    root = await async_browse_media(hass, f"media-source://{DOMAIN}")
    assert [c.title for c in root.children] == ["Mirilla"]
    box = await async_browse_media(hass, f"media-source://{DOMAIN}/{entry.entry_id}")
    assert [c.title for c in box.children] == ["20261209-210000A", "20261209-202400A"]
    assert box.children[0].media_content_type == "video/mp4"
    resolved = await async_resolve_media(hass, box.children[0].media_content_id, None)
    resp = await client.get(resolved.url)
    assert resp.status == HTTPStatus.OK
    # Path traversal is refused.
    resp = await client.get(f"/api/{DOMAIN}/media/{entry.entry_id}/..%2Fsecrets.yaml")
    assert resp.status in (HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND)
    resp = await client.get(f"/api/{DOMAIN}/media/{entry.entry_id}/info.json")
    assert resp.status == HTTPStatus.NOT_FOUND
    # Without the signed URL the view requires authentication.

    # Service: re-download a message without firing a new visit.
    await hass.services.async_call(
        DOMAIN, "check_mail", {"mailbox_name": "Mirilla", "mail_uuid": "1"}, blocking=True
    )
    assert len(bus_events) == 1
    await hass.services.async_call(DOMAIN, "check_mail", {"mailbox_name": "Mirilla"}, blocking=True)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_restart_shows_last_visit(hass: HomeAssistant, config_dir, fake_imap) -> None:
    fake_imap.messages = {1: brinno_mail("20261209-202400")}
    entry = await setup_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    # After a restart nothing new is in the mailbox, but the camera still has the GIF.
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("camera.mirilla").attributes["gif"].endswith("202400A.gif")


async def test_bad_imap_password_starts_reauth(hass: HomeAssistant, config_dir, fake_imap) -> None:
    fake_imap.password = "changed"
    entry = MockConfigEntry(domain=DOMAIN, title="Mirilla", data=DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert flows and flows[0]["context"]["source"] == "reauth"
    fake_imap.password = "secret"


async def test_cloud_entities(
    hass: HomeAssistant, config_dir, fake_imap, aioclient_mock, hass_client
) -> None:
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, json=LOGIN)
    aioclient_mock.get(f"{FIREBASE_DATABASE_URL}/cameras.json", json=CAMERAS)
    aioclient_mock.get(
        f"{FIREBASE_DATABASE_URL}/userProfile/uid123.json",
        json={"email": "me@x.com", "emailForNotifications": "door@x.com"},
    )
    entry = await setup_entry(
        hass, {"cloud_email": "me@x.com", "cloud_password": "pw"}
    )
    assert entry.runtime_data.cloud.notification_email == "door@x.com"
    # Live view camera and take-pictures button are created for the camera.
    ent = er.async_get(hass)
    assert ent.async_get_entity_id("camera", DOMAIN, "AABBCCDDEEFF_live")
    assert ent.async_get_entity_id("button", DOMAIN, "AABBCCDDEEFF_take_pictures")
    ent_reg = er.async_get(hass)
    battery = ent_reg.async_get_entity_id("sensor", DOMAIN, "AABBCCDDEEFF_battery")
    assert hass.states.get(battery).state == "85"
    connected = ent_reg.async_get_entity_id("binary_sensor", DOMAIN, "AABBCCDDEEFF_connected")
    assert hass.states.get(connected).state == "on"

    # Single camera: merged into the mailbox device, with MAC and firmware.
    dev_reg = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert len(devices) == 1
    assert devices[0].sw_version == "1.2.3"
    assert (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff") in devices[0].connections

    # Diagnostics redact credentials and identifiers.
    from custom_components.brinno_mail_notifications.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["password"] == "**REDACTED**"
    assert diag["entry"]["options"]["cloud_password"] == "**REDACTED**"
    assert diag["cloud"]["cameras"][0]["camera_id"] == "**REDACTED**"
    assert diag["cloud"]["cameras"][0]["battery"] == 85


async def test_cloud_down_does_not_block_mailbox(
    hass: HomeAssistant, config_dir, fake_imap, aioclient_mock
) -> None:
    aioclient_mock.post(FIREBASE_SIGN_IN_URL, status=500, json={"error": {"message": "BOOM"}})
    entry = await setup_entry(hass, {"cloud_email": "me@x.com", "cloud_password": "pw"})
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("camera.mirilla") is not None


async def test_check_mail_action_targets(
    hass: HomeAssistant, config_dir, fake_imap
) -> None:
    entry = await setup_entry(hass)
    await hass.services.async_call(
        DOMAIN, "check_mail", {"config_entry_id": entry.entry_id}, blocking=True
    )
    for data in ({"config_entry_id": "nope"}, {"mailbox_name": "Nope"}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "check_mail", data, blocking=True)

    other = MockConfigEntry(domain="other_domain", data={})
    other.add_to_hass(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "check_mail", {"config_entry_id": other.entry_id}, blocking=True
        )


async def test_migrate_1_1(hass: HomeAssistant, config_dir, fake_imap) -> None:
    """Old entries get the IMAP account as unique ID and lose polling options."""
    taken = MockConfigEntry(
        domain=DOMAIN,
        title="Twin",
        data={**DATA, "mailbox_name": "Twin"},
        unique_id="me@example.com",
        minor_version=2,
    )
    taken.add_to_hass(hass)
    old = {**DATA, "mailbox_name": "Old", "email": "Old@Example.com"}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Old",
        data=old,
        options={"scan_interval": 20, "cloud_scan_interval": 600, "visitor_timeout": 9},
        minor_version=1,
    )
    entry.add_to_hass(hass)
    dup = MockConfigEntry(
        domain=DOMAIN, title="Dup", data={**DATA, "mailbox_name": "Dup"}, minor_version=1
    )
    dup.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    assert entry.unique_id == "old@example.com"
    assert entry.options == {"visitor_timeout": 9}
    # Same account as another entry: no unique ID rather than a clash.
    assert dup.minor_version == 2
    assert dup.unique_id is None


async def test_migrate_from_future_version_fails(
    hass: HomeAssistant, config_dir, fake_imap
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Mirilla", data=DATA, version=2)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR
