# Changelog

Versions follow Home Assistant's scheme: `YEAR.MONTH.RELEASE`. Each section
below becomes the notes of its GitHub release (see the "Publicar versión"
workflow), so write it for users.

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
