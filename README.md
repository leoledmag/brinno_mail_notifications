# Brinno Mail Notifications

Home Assistant integration for the **Brinno DUO (SHC1000W)** peephole camera.

When the knocking or motion sensor fires, the Brinno cloud e-mails the pictures
from `noreplies@cameras.brinno.info` ("Your Brinno Duo door camera noticed some
activity"). This integration reads those e-mails over IMAP, saves the pictures,
builds an animated GIF and an MP4 for every visit, and exposes them in Home
Assistant. Optionally it also signs in to your Brinno DUO app account to add the
**live view** (same as "Live View" in the app), a button to take pictures, and
the battery, firmware and connection status of the camera.

> How it works (from analysing the official Android app): the Brinno cloud
> (Firebase) keeps the account and camera status but no pictures, so visit
> pictures come by e-mail. The live view goes through Brinno's camera server:
> a WebSocket session identified by the camera MAC and the account's
> notification e-mail, over which the camera sends JPEG frames.

## Prerequisites

- A Brinno DUO (SHC1000W) set up in the Brinno DUO app, with a
  **Notification email** configured in the app (that is where the visit
  pictures are sent).
- IMAP access to that mailbox: server, port, user and password. Gmail and
  Outlook need IMAP enabled and an *app password*.
- Optional: the e-mail and password of your Brinno DUO app account, for the
  live view and camera status.

## Installation

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=leoledmag&repository=brinno_mail_notifications&category=integration)

1. Click the button above to open this repository in HACS in your Home
   Assistant (HACS offers to add it if it is not listed yet), then download
   **Brinno Mail Notifications**. Or, in HACS, add this repository as a custom
   repository (category: Integration) and install it. Or, by hand: download
   `brinno_mail_notifications.zip` from the
   [latest release](https://github.com/leoledmag/brinno_mail_notifications/releases/latest)
   and unzip it into `config/custom_components/brinno_mail_notifications/`.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Brinno Mail Notifications**.

## Configuration

The integration is translated into English, Spanish, Catalan, German, French,
Dutch, Italian, Polish, Russian, Ukrainian, Brazilian Portuguese, Swedish,
Danish, Czech and Simplified Chinese.

Setup asks for the mailbox that receives the Brinno alerts (the "Notification
email" set in the Brinno DUO app): name, IMAP server, port, SSL, e-mail,
password, and whether to mark the e-mails as read or delete them. The
connection is tested before the entry is created.

**Options** (the *Configure* button on the integration):

| Option | Default | |
|---|---|---|
| IMAP folder | `INBOX` | Use it if a mail rule moves the alerts to a folder |
| Sender filter | `noreplies@cameras.brinno.info` | Empty = any sender |
| Subject filter | `Your Brinno Duo door camera noticed some activity` | Empty = any subject |
| Visitor sensor on time | 60 s | |
| Brinno DUO app e-mail / password | empty | Optional: enables the camera status entities |
| Maximum live view per session | 120 s | The camera runs on batteries |

The mailbox is checked every 30 seconds and the Brinno cloud every 5 minutes.
To check the mailbox at other moments, call the `check_mail` action from an
automation (or `homeassistant.update_entity` on any of its entities).

Adding the same mailbox (IMAP account) twice is refused.

## Entities

For each mailbox (one device):

| Entity | Description |
|---|---|
| `camera.<mailbox>` | Last visit as an animated GIF. Attributes: `last_visit`, `gif`, `mp4`, `images`, `mail_uid` |
| `sensor.<mailbox>_last_visit` | Time of the last visit |
| `binary_sensor.<mailbox>_visitor` | On for a while after each new visit |
| `event.<mailbox>_visit` | Doorbell event: fires `ring` with the paths of the pictures, GIF and MP4 |
| `sensor.<mailbox>_last_mailbox_check` | Diagnostic, disabled by default |

With the Brinno DUO account set in the options, per camera:

| Entity | Description |
|---|---|
| `sensor.<camera>_battery` | Battery level reported by the camera |
| `sensor.<camera>_last_contact` | Last time the camera talked to the cloud |
| `sensor.<camera>_firmware` | Firmware version (diagnostic) |
| `binary_sensor.<camera>_connected` | Connection flag (diagnostic) |
| `camera.<camera>_live` | Live view through the Brinno camera server (MJPEG, and H.264 stream for HLS / Google Home) |
| `button.<camera>_take_pictures` | Makes the camera take a picture sequence |

### Live view and battery

The live view only connects while someone is watching it (the camera's
more-info dialog, or a card with `camera_view: live`) and stops after the
maximum time set in the options; open it again to continue. Still snapshots of
`camera.<camera>_live` never wake the camera: they show the last live frame, or
the last visit when there is none. If the camera is asleep or offline the
server answers with an error and the stream ends.

### Google Home / Google Assistant

`camera.<camera>_live` supports streaming: Home Assistant encodes the live
JPEG frames to H.264 with ffmpeg while a stream is being watched, so the camera
can be exposed to Google Assistant and shown on a Nest Hub, Chromecast or
Google TV ("Hey Google, show the peephole on the TV"). With the manual
`google_assistant` integration, expose it in `configuration.yaml`:

```yaml
google_assistant:
  entity_config:
    camera.mirilla_live:
      name: "Peephole"
      expose: true
```

then ask "Hey Google, sync my devices". Google needs Home Assistant reachable
over HTTPS from the internet. The first picture takes about 15 seconds (the
camera has to wake up), and every viewing wakes the camera, so it uses battery.

Every new visit also fires the `brinno_mail_notifications_visit` event on the
bus, with `mailbox_name`, `uid`, `date`, `subject`, `images`, `gif` and `mp4`.

Files are stored in `config/brinno/<mailbox>/` (GIF and MP4 per visit, the
pictures in `images/`). All visits can be browsed and played from
**Media → Brinno**.

## Actions

`brinno_mail_notifications.check_mail` checks a mailbox for new alerts now.

| Field | Required | Description |
|---|---|---|
| `config_entry_id` | one of the two | The Brinno mailbox (config entry) to check |
| `mailbox_name` | one of the two | Name of the mailbox, as entered during setup |
| `mail_uuid` | no | IMAP UID of one message to download again |

```yaml
action: brinno_mail_notifications.check_mail
data:
  mailbox_name: Mirilla
```

It fails with an error if the mailbox does not exist or is not loaded.

## Example: send the visit to your phone

```yaml
automation:
  - alias: "Brinno: visit at the door"
    triggers:
      - trigger: state
        entity_id: event.mirilla_visit
    actions:
      - action: notify.mobile_app_my_phone
        data:
          title: "Someone at the door"
          message: "{{ as_timestamp(trigger.to_state.state) | timestamp_custom('%H:%M') }}"
          data:
            image: "/api/camera_proxy/camera.mirilla"
```

## Removal

1. **Settings → Devices & services → Brinno Mail Notifications**, open the
   mailbox, then **⋮ → Delete**.
2. Optional: delete the saved pictures and videos in `config/brinno/<mailbox>/`.
3. If installed with HACS, remove the integration in HACS and restart Home
   Assistant.

Nothing changes in your Brinno account or the camera: the alert e-mails keep
arriving, so remove the Notification email in the Brinno DUO app if you no
longer want them.

## Versions

Since 2026.12.0 versions follow Home Assistant's scheme: `YEAR.MONTH.RELEASE`
(for example `2026.12.0`, then `2026.12.1`, then `2027.1.0`). The release tag
on GitHub is the version itself, without a leading `v`. Breaking changes are
listed in the release notes and in [CHANGELOG.md](CHANGELOG.md).

To publish a version:

1. Set `"version"` in `custom_components/brinno_mail_notifications/manifest.json`.
2. Add a `## <version>` section to `CHANGELOG.md`; it becomes the release notes.
3. Merge into `main`, then **Actions → Publicar versión → Run workflow**.

The workflow runs the HACS and hassfest validations and the tests, then
creates the release with `brinno_mail_notifications.zip` attached. It stops
without publishing if a check fails, the tag already exists, or the
changelog section is missing.

## Upgrading from 2.0 to 2026.12

The mailbox and cloud update intervals are no longer options (they are fixed
at 30 s and 5 min); any value saved before is dropped when upgrading.

## Upgrading from 1.x

Existing entries keep working: same domain, same `camera.<mailbox>` entity,
same `config/brinno/<mailbox>/` folder and `info.json` cursor, so no e-mail is
downloaded twice. The old "Brinno Mail Sensor" now shows the time of the last
visit instead of the text "Mail Checked".

## Brinno DUO web (no app needed)

`docs/` contains a small web app that does what the Brinno DUO phone app does,
straight from the browser, published with GitHub Pages:

**https://leoledmag.github.io/brinno_mail_notifications/**

- Sign in with your Brinno DUO account (or create one / reset the password).
- List, add, rename and remove cameras; battery, firmware, last contact.
- Live view, take pictures, browse the SD card and download its pictures.
- Notification e-mail setting.
- Wi-Fi setup: sends the Wi-Fi password to the camera with colour flashes,
  exactly like the app.

It is plain HTML/CSS/JavaScript with no build step and no server of its own:
the browser talks directly to Brinno's Firebase project and camera server.
The session is kept in the browser's local storage until you sign out.
Tests: `cd web-tests && npm install && npm test`.

Limitations: a camera assigned to an unencrypted `ws://` camera server cannot
be reached from an `https` page (the browser blocks it); and if Brinno ever
restricts its API key to its own sites, sign-in from this page will fail.

Not affiliated with Brinno.

## License

MIT. See [LICENSE](LICENSE).
