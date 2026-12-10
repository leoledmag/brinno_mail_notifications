"""Tests for the IMAP handler (no Home Assistant needed)."""

from __future__ import annotations

import json
import os

import pytest

from custom_components.brinno_mail_notifications.const import (
    DEFAULT_SENDER_FILTER,
    DEFAULT_SUBJECT_FILTER,
)
from custom_components.brinno_mail_notifications.mail_handler import (
    FIRST_RUN_MAX_MESSAGES,
    MailAuthError,
    MailFolderError,
    MailHandler,
)

from .conftest import brinno_mail


def make_handler(tmp_path, **kwargs) -> MailHandler:
    args = dict(
        imap_server="imap.example.com",
        imap_port=993,
        use_ssl=True,
        email_address="me@example.com",
        password="secret",
        mailbox_name="Mirilla",
        mark_as_read=False,
        delete_after_download=False,
        media_path=str(tmp_path),
        sender_filter=DEFAULT_SENDER_FILTER,
        subject_filter=DEFAULT_SUBJECT_FILTER,
    )
    args.update(kwargs)
    return MailHandler(**args)


def test_new_visit_builds_media_and_cursor(tmp_path, fake_imap):
    fake_imap.messages = {
        10: brinno_mail("20261209-202400"),
        11: brinno_mail("x", sender="Newsletter <news@shop.com>", subject="Offers"),
    }
    handler = make_handler(tmp_path)
    os.makedirs(handler.image_dir)

    visits = handler.check_mail()

    assert [v.uid for v in visits] == [10]
    visit = visits[0]
    assert len(visit.images) == 3
    assert visit.gif.endswith("Mirilla/20261209-202400A.gif")
    assert os.path.getsize(visit.gif) > 0
    assert visit.mp4 and os.path.getsize(visit.mp4) > 0
    assert visit.date.tzinfo is not None
    info = json.loads((tmp_path / "Mirilla" / "info.json").read_text())
    assert info["uid"] == 10 and info["uidvalidity"] == 1

    # Nothing new on the next poll.
    assert handler.check_mail() == []

    # A new alert arrives.
    fake_imap.messages[12] = brinno_mail("20261209-210000")
    visits = handler.check_mail()
    assert [v.uid for v in visits] == [12]
    assert handler.latest_visit_on_disk().gif.endswith("20261209-210000A.gif")
    assert handler.list_media()[0].startswith("20261209-210000A")


def test_first_run_is_limited(tmp_path, fake_imap):
    fake_imap.messages = {uid: brinno_mail(f"2026120{uid % 10}-0000{uid:02d}") for uid in range(1, 12)}
    handler = make_handler(tmp_path)
    os.makedirs(handler.image_dir)
    visits = handler.check_mail()
    assert len(visits) == FIRST_RUN_MAX_MESSAGES
    assert visits[-1].uid == 11


def test_v1_info_json_is_honoured(tmp_path, fake_imap):
    """An info.json written by v1 (no uidvalidity) keeps working."""
    folder = tmp_path / "Mirilla"
    folder.mkdir()
    (folder / "info.json").write_text(json.dumps({"date": "2026-12-01T10:00:00+00:00", "uid": 20}))
    fake_imap.messages = {19: brinno_mail("old1"), 20: brinno_mail("old2"), 21: brinno_mail("new")}
    handler = make_handler(tmp_path)
    assert [v.uid for v in handler.check_mail()] == [21]


def test_uidvalidity_change_restarts_by_date(tmp_path, fake_imap):
    fake_imap.messages = {5: brinno_mail("a")}
    handler = make_handler(tmp_path)
    os.makedirs(handler.image_dir)
    handler.check_mail()
    fake_imap.uidvalidity = 2
    fake_imap.messages = {1: brinno_mail("b")}
    assert [v.uid for v in handler.check_mail()] == [1]


def test_mark_read_and_delete_need_writable_folder(tmp_path, fake_imap):
    fake_imap.messages = {3: brinno_mail("c")}
    handler = make_handler(tmp_path, mark_as_read=True, delete_after_download=True)
    os.makedirs(handler.image_dir)
    handler.check_mail()
    assert fake_imap.flags[3]
    assert 3 not in fake_imap.messages


def test_service_redownload_keeps_cursor(tmp_path, fake_imap):
    fake_imap.messages = {7: brinno_mail("d"), 8: brinno_mail("e")}
    handler = make_handler(tmp_path)
    os.makedirs(handler.image_dir)
    handler.check_mail()
    visits = handler.check_mail(mail_id="7")
    assert [v.uid for v in visits] == [7]
    info = json.loads((tmp_path / "Mirilla" / "info.json").read_text())
    assert info["uid"] == 8


def test_attachment_names_cannot_escape_folder(tmp_path, fake_imap):
    raw = brinno_mail("../../evil").replace(b'filename="../../evilA.jpg"', b'filename="../../evilA.jpg"')
    fake_imap.messages = {1: raw}
    handler = make_handler(tmp_path)
    os.makedirs(handler.image_dir)
    visit = handler.check_mail()[0]
    for path in visit.images:
        assert os.path.dirname(path) == handler.image_dir


def test_errors(tmp_path, fake_imap):
    with pytest.raises(MailAuthError):
        make_handler(tmp_path, password="wrong").test_connection()
    with pytest.raises(MailFolderError):
        make_handler(tmp_path, folder="Nope").test_connection()
    make_handler(tmp_path, folder="Brinno").test_connection()
