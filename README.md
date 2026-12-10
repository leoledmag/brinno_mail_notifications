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

## Installation

1. In HACS, add this repository as a custom repository (category: Integration)
   and install **Brinno Mail Notifications**, or copy
   `custom_components/brinno_mail_notifications` into your `config/custom_components`.
2. Restart Home Assistant.
3. **Settings → Devices & services → Add integration → Brinno Mail Notifications**.

## Configuration

Setup asks for the mailbox that receives the Brinno alerts (the "Notification
email" set in the Brinno DUO app): name, IMAP server, port, SSL, e-mail,
password, and whether to mark the e-mails as read or delete them. The
connection is tested before the entry is created.

**Options** (the *Configure* button on the integration):

| Option | Default | |
|---|---|---|
| Mailbox check interval | 30 s | |
| IMAP folder | `INBOX` | Use it if a mail rule moves the alerts to a folder |
| Sender filter | `noreplies@cameras.brinno.info` | Empty = any sender |
| Subject filter | `Your Brinno Duo door camera noticed some activity` | Empty = any subject |
| Visitor sensor on time | 60 s | |
| Brinno DUO app e-mail / password | empty | Optional: enables the camera status entities |
| Brinno cloud update interval | 300 s | |
| Maximum live view per session | 120 s | The camera runs on batteries |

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
| `camera.<camera>_live` | Live view (MJPEG) through the Brinno camera server |
| `button.<camera>_take_pictures` | Makes the camera take a picture sequence |

### Live view and battery

The live view only connects while someone is watching it (the camera's
more-info dialog, or a card with `camera_view: live`) and stops after the
maximum time set in the options; open it again to continue. Still snapshots of
`camera.<camera>_live` never wake the camera: they show the last live frame, or
the last visit when there is none. If the camera is asleep or offline the
server answers with an error and the stream ends.

Every new visit also fires the `brinno_mail_notifications_visit` event on the
bus, with `mailbox_name`, `uid`, `date`, `subject`, `images`, `gif` and `mp4`.

Files are stored in `config/brinno/<mailbox>/` (GIF and MP4 per visit, the
pictures in `images/`). All visits can be browsed and played from
**Media → Brinno**.

## Service

`brinno_mail_notifications.check_mail` checks the mailbox now
(`mailbox_name`), or downloads one message again (`mail_uuid`, the IMAP UID).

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
