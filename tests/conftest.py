"""Shared fixtures: a fake IMAP server holding Brinno-like alert e-mails."""

from __future__ import annotations

from datetime import UTC, datetime
from email.message import EmailMessage
import io
from unittest.mock import patch

from PIL import Image
import pytest

SENDER = "Brinno <noreplies@cameras.brinno.info>"
SUBJECT = "Your Brinno Duo door camera noticed some activity"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def jpeg(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return buf.getvalue()


def brinno_mail(stamp: str, sender: str = SENDER, subject: str = SUBJECT, pictures: int = 3) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "me@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Wed, 09 Dec 2026 20:24:00 +0100"
    msg.set_content("Activity detected")
    for i in range(pictures):
        msg.add_attachment(
            jpeg((40 * i, 100, 200)),
            maintype="image",
            subtype="jpeg",
            filename=f"{stamp}{'ABC'[i]}.jpg",
        )
    return msg.as_bytes()


class FakeIMAP:
    """Minimal stand-in for imapclient.IMAPClient."""

    messages: dict[int, bytes] = {}
    uidvalidity = 1
    password = "secret"
    folders = {"INBOX"}
    flags: dict[int, set] = {}
    deleted: set[int] = set()
    instances = 0

    def __init__(self, host, port=None, ssl=True, ssl_context=None, timeout=None):
        type(self).instances += 1
        self.normalise_times = True

    def login(self, user, password):
        from imapclient.exceptions import LoginError

        if password != self.password:
            raise LoginError("[AUTHENTICATIONFAILED] Invalid credentials")

    def select_folder(self, folder, readonly=False):
        from imapclient.exceptions import IMAPClientError

        if folder not in self.folders:
            raise IMAPClientError("select failed: no such folder")
        self.readonly = readonly
        return {b"UIDVALIDITY": self.uidvalidity, b"EXISTS": len(self.messages)}

    def search(self, criteria, charset=None):
        crit = list(criteria)
        uids = sorted(self.messages)
        out = []
        for uid in uids:
            raw = self.messages[uid].decode(errors="ignore")
            ok = True
            i = 0
            while i < len(crit):
                key = crit[i]
                if key == "ALL":
                    i += 1
                    continue
                val = crit[i + 1]
                if key == "FROM":
                    ok &= "From: " in raw and str(val).lower() in raw.lower()
                elif key == "SUBJECT":
                    ok &= str(val).lower() in raw.lower()
                elif key == "UID":
                    start = int(str(val).split(":")[0])
                    ok &= uid >= start or uid == max(uids)
                elif key == "SINCE":
                    pass
                i += 2
            if ok:
                out.append(uid)
        return out

    def fetch(self, uids, parts):
        return {
            uid: {b"BODY[]": self.messages[uid], b"INTERNALDATE": datetime(2026, 12, 9, 19, 24, uid % 60, tzinfo=UTC)}
            for uid in uids
            if uid in self.messages
        }

    def add_flags(self, uid, flags):
        assert not self.readonly
        self.flags.setdefault(uid, set()).update(flags)

    def delete_messages(self, uid):
        assert not self.readonly
        self.deleted.add(uid)

    def expunge(self):
        for uid in list(self.deleted):
            self.messages.pop(uid, None)

    def logout(self):
        pass


@pytest.fixture
def config_dir(hass, tmp_path):
    """Keep media files of each test in its own temporary folder."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture
def fake_imap():
    FakeIMAP.messages = {}
    FakeIMAP.uidvalidity = 1
    FakeIMAP.flags = {}
    FakeIMAP.deleted = set()
    FakeIMAP.folders = {"INBOX", "Brinno"}
    FakeIMAP.instances = 0
    with patch(
        "custom_components.brinno_mail_notifications.mail_handler.imapclient.IMAPClient",
        FakeIMAP,
    ):
        yield FakeIMAP
