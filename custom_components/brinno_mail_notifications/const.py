"""Constants for Brinno Mail Notifications."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "brinno_mail_notifications"
MANUFACTURER: Final = "Brinno"
MODEL: Final = "DUO SHC1000W"

# Folder (inside /config) where pictures, GIFs and MP4s are stored, one
# sub-folder per mailbox. Kept from v1 so existing media stays usable.
MEDIA_FOLDER: Final = "brinno"

# --- Config entry data (unchanged from v1) -------------------------------
CONF_MAILBOX_NAME: Final = "mailbox_name"
CONF_IMAP_SERVER: Final = "imap_server"
CONF_IMAP_PORT: Final = "imap_port"
CONF_USE_SSL: Final = "use_ssl"
CONF_EMAIL: Final = "email"
CONF_PASSWORD: Final = "password"
CONF_MARK_AS_READ: Final = "mark_as_read"
CONF_DELETE_AFTER_DOWNLOAD: Final = "delete_after_download"

# --- Options (new in v2) -------------------------------------------------
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_IMAP_FOLDER: Final = "imap_folder"
CONF_SENDER_FILTER: Final = "sender_filter"
CONF_SUBJECT_FILTER: Final = "subject_filter"
CONF_VISITOR_TIMEOUT: Final = "visitor_timeout"
CONF_CLOUD_EMAIL: Final = "cloud_email"
CONF_CLOUD_PASSWORD: Final = "cloud_password"
CONF_CLOUD_SCAN_INTERVAL: Final = "cloud_scan_interval"
CONF_LIVE_MAX_SECONDS: Final = "live_max_seconds"

DEFAULT_SCAN_INTERVAL: Final = 30  # seconds
DEFAULT_IMAP_FOLDER: Final = "INBOX"
# Sender and subject of the alert e-mails sent by the Brinno cloud.
DEFAULT_SENDER_FILTER: Final = "noreplies@cameras.brinno.info"
DEFAULT_SUBJECT_FILTER: Final = "Your Brinno Duo door camera noticed some activity"
DEFAULT_VISITOR_TIMEOUT: Final = 60  # seconds
DEFAULT_CLOUD_SCAN_INTERVAL: Final = 300  # seconds
DEFAULT_LIVE_MAX_SECONDS: Final = 120  # seconds of live view per session

# --- Brinno DUO cloud (public client config of the official app) ---------
FIREBASE_API_KEY: Final = "AIzaSyAZtuEVFCjCkTFKPN98Jrc8r1zNJTxoSXA"
FIREBASE_DATABASE_URL: Final = "https://brinnophv.firebaseio.com"
FIREBASE_SIGN_IN_URL: Final = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
)
FIREBASE_REFRESH_URL: Final = "https://securetoken.googleapis.com/v1/token"

# --- Events / services ---------------------------------------------------
EVENT_VISIT: Final = f"{DOMAIN}_visit"
# Doorbell event entities must use the "ring" event type.
EVENT_TYPE_VISIT: Final = "ring"
SERVICE_CHECK_MAIL: Final = "check_mail"
ATTR_MAIL_UUID: Final = "mail_uuid"

MEDIA_VIEW_URL: Final = f"/api/{DOMAIN}/media"
