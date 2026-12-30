# Changelog

Versions follow Home Assistant's scheme: `YEAR.MONTH.RELEASE`. Each section
below becomes the notes of its GitHub release (see the "Publicar versión"
workflow), so write it for users.

## Unreleased

### Security

- The H.264 feed of the live view (`/api/brinno_mail_notifications/live_ts/…`)
  now requires authentication. Before, anyone who could reach Home Assistant
  and had the URL could watch the door camera, and wake it, also over remote
  access. Home Assistant's stream worker and go2rtc now receive a signed URL
  that expires after two hours and is replaced before then. Nothing changes
  for dashboards, Google Home or other stream users.

## 2026.12.2

### New

- The live view camera (`camera.<camera>_live`) now supports streaming, so it
  can be exposed to **Google Home / Google Assistant** (and other HLS or WebRTC
  players) and watched on a Nest Hub, Chromecast or Google TV. The JPEG frames
  of the live view are encoded to H.264 with ffmpeg on demand; nothing runs
  while nobody is watching, and the camera only wakes up when a stream is
  requested (still limited by the maximum live view per session).
- In Home Assistant's own dashboard the live view now also plays through the
  stream (HLS or WebRTC) instead of MJPEG, which adds a few seconds of delay.

## 2026.12.1

### Fixed

- When the Brinno DUO app account rejects its password, the integration no
  longer keeps signing in with the old password every 5 minutes. It stops
  polling the cloud and asks for the new Brinno DUO password (Settings →
  Devices & services shows it as a reauthentication), also when this happens
  during startup. A rejected
  mailbox password still asks for the IMAP password. Network errors are
  retried as before.
- An expired Brinno cloud session is renewed instead of being treated as a
  wrong password.
- Rate limits, server errors and timeouts from the Brinno cloud are never
  treated as a wrong password: they are retried on the next update.

## 2026.12.0

First release with Home Assistant style versioning (`YEAR.MONTH.RELEASE`).

### Breaking changes

- The **mailbox check interval** and **Brinno cloud update interval** are no
  longer options. They are fixed at 30 seconds and 5 minutes; any value saved
  before is dropped when upgrading. To check the mailbox at other moments,
  call the `brinno_mail_notifications.check_mail` action from an automation.
- The same mailbox (IMAP account) can no longer be added twice.

### New

- Translations into 15 languages: English, Spanish, Catalan, German, French,
  Dutch, Italian, Polish, Russian, Ukrainian, Brazilian Portuguese, Swedish,
  Danish, Czech and Simplified Chinese.
- The `check_mail` action also accepts `config_entry_id` to pick the mailbox.
- Every setup field now has a description.
- Brand icons for Home Assistant 2026.3 and later.

### Under the hood

- Meets the Bronze tier of the Home Assistant integration quality scale
  (`quality_scale.yaml`).
- HACS and hassfest validation and the test suite run on every push.
- `pillow` is no longer listed as a requirement (Home Assistant ships it).
