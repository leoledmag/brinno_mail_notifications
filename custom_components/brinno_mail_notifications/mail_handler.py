"""Download the Brinno DUO alert e-mails and build GIF/MP4 files.

When the knocking or motion sensor fires, the Brinno cloud sends an e-mail
from ``noreplies@cameras.brinno.info`` with the subject "Your Brinno Duo door
camera noticed some activity" and several JPEG pictures attached. Those
e-mails are the only place where the pictures leave the camera (the Brinno
cloud itself stores none).

Everything in this module is blocking and runs in an executor thread.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import email
from email.header import decode_header, make_header
from email.message import Message
import json
import logging
import os
import re
import ssl

import imapclient
from imapclient.exceptions import IMAPClientError, LoginError

_LOGGER = logging.getLogger(__name__)

IMAP_TIMEOUT = 30
# On the very first run (no info.json yet) only the most recent alert e-mails
# are downloaded, instead of the whole mailbox history.
FIRST_RUN_MAX_MESSAGES = 5
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class MailError(Exception):
    """Base error."""


class MailAuthError(MailError):
    """Login rejected."""


class MailConnectionError(MailError):
    """Server unreachable or connection lost."""


class MailFolderError(MailError):
    """The folder does not exist."""


@dataclass(slots=True)
class Visit:
    """One visit = one alert e-mail and the files built from it."""

    uid: int
    date: datetime
    subject: str = ""
    images: list[str] = field(default_factory=list)
    gif: str | None = None
    mp4: str | None = None

    @property
    def base_name(self) -> str | None:
        path = self.gif or self.mp4 or (self.images[0] if self.images else None)
        return os.path.splitext(os.path.basename(path))[0] if path else None

    def as_dict(self) -> dict:
        return {
            "uid": self.uid,
            "date": self.date.isoformat(),
            "subject": self.subject,
            "images": list(self.images),
            "gif": self.gif,
            "mp4": self.mp4,
        }


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (UnicodeError, LookupError, ValueError):
        return value


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.astimezone()  # naive = local time of this machine
    return value


class MailHandler:
    """IMAP poller for one mailbox."""

    def __init__(
        self,
        imap_server: str,
        imap_port: int,
        use_ssl: bool,
        email_address: str,
        password: str,
        mailbox_name: str,
        mark_as_read: bool,
        delete_after_download: bool,
        media_path: str,
        folder: str = "INBOX",
        sender_filter: str = "",
        subject_filter: str = "",
    ) -> None:
        self.imap_server = imap_server
        self.imap_port = imap_port
        self.use_ssl = use_ssl
        self.email_address = email_address
        self.password = password
        self.mailbox_name = mailbox_name
        self.mark_as_read = mark_as_read
        self.delete_after_download = delete_after_download
        self.folder = folder or "INBOX"
        self.sender_filter = (sender_filter or "").strip()
        self.subject_filter = (subject_filter or "").strip()
        self.media_path = os.path.join(media_path, mailbox_name)
        self.image_dir = os.path.join(self.media_path, "images")
        self.info_file = os.path.join(self.media_path, "info.json")

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _connect(self) -> imapclient.IMAPClient:
        try:
            client = imapclient.IMAPClient(
                self.imap_server,
                port=self.imap_port,
                ssl=self.use_ssl,
                ssl_context=ssl.create_default_context() if self.use_ssl else None,
                timeout=IMAP_TIMEOUT,
            )
        except (TimeoutError, OSError, ssl.SSLError, IMAPClientError) as err:
            raise MailConnectionError(
                f"{self.imap_server}:{self.imap_port}: {err}"
            ) from err
        client.normalise_times = False  # keep the server's time zone
        try:
            client.login(self.email_address, self.password)
        except LoginError as err:
            self._logout(client)
            raise MailAuthError(str(err)) from err
        except (IMAPClientError, OSError) as err:
            self._logout(client)
            raise MailConnectionError(str(err)) from err
        return client

    @staticmethod
    def _logout(client: imapclient.IMAPClient) -> None:
        try:
            client.logout()
        except (IMAPClientError, OSError):
            pass

    def _select(self, client: imapclient.IMAPClient, readonly: bool) -> dict:
        try:
            return client.select_folder(self.folder, readonly=readonly)
        except (IMAPClientError, OSError) as err:
            raise MailFolderError(f"{self.folder}: {err}") from err

    def test_connection(self) -> None:
        """Log in and open the folder. Raises a MailError subclass on failure."""
        client = self._connect()
        try:
            self._select(client, readonly=True)
        finally:
            self._logout(client)

    # ------------------------------------------------------------------
    # info.json (same format as v1, plus "uidvalidity")
    # ------------------------------------------------------------------
    def _load_info(self) -> dict:
        try:
            with open(self.info_file, encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as err:
            _LOGGER.warning("Could not read %s: %s", self.info_file, err)
            return {}
        return data if isinstance(data, dict) else {}

    def _save_info(self, date: datetime, uid: int, uidvalidity: int | None) -> None:
        data = {"date": date.isoformat(), "uid": uid}
        if uidvalidity is not None:
            data["uidvalidity"] = uidvalidity
        tmp = f"{self.info_file}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as file:
                json.dump(data, file)
            os.replace(tmp, self.info_file)
        except OSError as err:
            _LOGGER.error("Could not write %s: %s", self.info_file, err)

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------
    def _criteria(self) -> tuple[list, str | None]:
        criteria: list = []
        if self.sender_filter:
            criteria += ["FROM", self.sender_filter]
        if self.subject_filter:
            criteria += ["SUBJECT", self.subject_filter]
        charset = None
        if any(isinstance(c, str) and not c.isascii() for c in criteria):
            charset = "UTF-8"
        return criteria, charset

    def check_mail(self, mail_id: int | str | None = None) -> list[Visit]:
        """Download new alert e-mails and return the visits built from them.

        With ``mail_id`` only that message is (re)downloaded and the
        "last processed" marker is left untouched.
        """
        os.makedirs(self.image_dir, exist_ok=True)
        writable = self.mark_as_read or self.delete_after_download
        client = self._connect()
        visits: list[Visit] = []
        try:
            selected = self._select(client, readonly=not writable)
            uidvalidity = selected.get(b"UIDVALIDITY")
            uidvalidity = int(uidvalidity) if uidvalidity is not None else None

            if mail_id is not None:
                uids = [int(mail_id)]
            else:
                uids = self._new_uids(client, uidvalidity)
            _LOGGER.debug("%s: %d message(s) to process", self.mailbox_name, len(uids))

            deleted = False
            for uid in uids:
                visit = self._process(client, uid)
                if visit is not None:
                    visits.append(visit)
                if mail_id is None:
                    self._save_info(
                        visit.date if visit else datetime.now(UTC), uid, uidvalidity
                    )
                if visit is not None and writable:
                    try:
                        if self.mark_as_read:
                            client.add_flags(uid, [imapclient.SEEN])
                        if self.delete_after_download:
                            client.delete_messages(uid)
                            deleted = True
                    except IMAPClientError as err:
                        _LOGGER.warning("Could not flag message %s: %s", uid, err)
            if deleted:
                try:
                    client.expunge()
                except IMAPClientError as err:
                    _LOGGER.debug("EXPUNGE failed: %s", err)
        except (IMAPClientError, OSError) as err:
            raise MailConnectionError(str(err)) from err
        finally:
            self._logout(client)
        return visits

    def _new_uids(self, client: imapclient.IMAPClient, uidvalidity: int | None) -> list[int]:
        info = self._load_info()
        last_uid = info.get("uid")
        last_date = None
        if info.get("date"):
            try:
                last_date = datetime.fromisoformat(info["date"])
            except ValueError:
                last_date = None
        if (
            last_uid is not None
            and uidvalidity is not None
            and info.get("uidvalidity") not in (None, uidvalidity)
        ):
            _LOGGER.info("UIDVALIDITY of %s changed; searching by date", self.folder)
            last_uid = None

        criteria, charset = self._criteria()
        if last_uid is not None:
            criteria = [*criteria, "UID", f"{int(last_uid) + 1}:*"]
        elif last_date is not None:
            criteria = [*criteria, "SINCE", last_date.date()]
        found = sorted(client.search(criteria or ["ALL"], charset=charset))
        if last_uid is not None:
            # "n:*" always matches the newest message even if its UID < n.
            found = [uid for uid in found if uid > int(last_uid)]
        elif last_date is None:
            found = found[-FIRST_RUN_MAX_MESSAGES:]
        return found

    def _process(self, client: imapclient.IMAPClient, uid: int) -> Visit | None:
        response = client.fetch([uid], ["BODY.PEEK[]", "INTERNALDATE"])
        data = response.get(uid)
        if not data:
            _LOGGER.debug("Message %s not found", uid)
            return None
        raw = data.get(b"BODY[]")
        if not raw:
            return None
        msg = email.message_from_bytes(raw)
        subject = _decode(msg.get("Subject"))
        sender = _decode(msg.get("From"))
        # Double check the filters (server-side SEARCH may be lenient).
        if self.sender_filter and self.sender_filter.lower() not in sender.lower():
            return None
        if self.subject_filter and self.subject_filter.lower() not in subject.lower():
            return None

        images = self._save_images(msg, uid)
        if not images:
            _LOGGER.debug("Message %s has no pictures", uid)
            return None
        visit = Visit(
            uid=uid,
            date=_aware(data.get(b"INTERNALDATE")),
            subject=subject,
            images=images,
        )
        visit.gif, visit.mp4 = self._create_media_files(images)
        _LOGGER.info("%s: new visit from message %s (%d pictures)", self.mailbox_name, uid, len(images))
        return visit

    def _save_images(self, msg: Message, uid: int) -> list[str]:
        saved: list[str] = []
        for index, part in enumerate(msg.walk()):
            if part.is_multipart() or part.get_content_maintype() != "image":
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            filename = os.path.basename(_decode(part.get_filename()) or "")
            filename = _SAFE_NAME.sub("_", filename).strip("._")
            if not filename:
                filename = f"{uid}_{index}.jpg"
            path = os.path.join(self.image_dir, filename)
            with open(path, "wb") as file:
                file.write(payload)
            saved.append(path)
        saved.sort()  # Brinno names pictures by time, so this is chronological
        return saved

    def _create_media_files(self, image_files: list[str]) -> tuple[str | None, str | None]:
        """Build an animated GIF and an MP4 from the pictures of one visit."""
        from PIL import Image  # pylint: disable=import-outside-toplevel

        base = os.path.splitext(os.path.basename(image_files[0]))[0]
        gif_path = os.path.join(self.media_path, f"{base}.gif")
        mp4_path = os.path.join(self.media_path, f"{base}.mp4")

        gif: str | None = None
        try:
            frames = [Image.open(path).convert("RGB") for path in image_files]
            frames[0].save(
                gif_path,
                save_all=True,
                append_images=frames[1:],
                duration=500,
                loop=0,
            )
            gif = gif_path
        except (OSError, ValueError) as err:
            _LOGGER.error("Could not build GIF %s: %s", gif_path, err)

        mp4: str | None = None
        try:
            import imageio.v2 as imageio  # pylint: disable=import-outside-toplevel

            with imageio.get_writer(
                mp4_path, fps=2, codec="libx264", macro_block_size=8
            ) as writer:
                for path in image_files:
                    writer.append_data(imageio.imread(path))
            mp4 = mp4_path
        except Exception as err:  # noqa: BLE001 - ffmpeg failures are varied
            _LOGGER.warning("Could not build MP4 %s: %s", mp4_path, err)
        return gif, mp4

    # ------------------------------------------------------------------
    # Restore after restart
    # ------------------------------------------------------------------
    def latest_visit_on_disk(self) -> Visit | None:
        """Rebuild the last visit from the files already in the media folder."""
        try:
            names = os.listdir(self.media_path)
        except FileNotFoundError:
            return None
        bases = sorted(
            {os.path.splitext(n)[0] for n in names if n.endswith((".gif", ".mp4"))}
        )
        if not bases:
            return None
        base = bases[-1]
        gif = os.path.join(self.media_path, f"{base}.gif")
        mp4 = os.path.join(self.media_path, f"{base}.mp4")
        reference = gif if os.path.exists(gif) else mp4
        info = self._load_info()
        return Visit(
            uid=int(info.get("uid") or 0),
            date=datetime.fromtimestamp(os.path.getmtime(reference), UTC),
            images=[],
            gif=gif if os.path.exists(gif) else None,
            mp4=mp4 if os.path.exists(mp4) else None,
        )

    def list_media(self) -> list[str]:
        """Return the GIF/MP4 file names, newest first."""
        try:
            names = os.listdir(self.media_path)
        except FileNotFoundError:
            return []
        return sorted((n for n in names if n.endswith((".gif", ".mp4"))), reverse=True)
