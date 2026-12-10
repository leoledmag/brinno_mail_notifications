"""Media source: browse and play the visits (GIF and MP4) of each mailbox."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_player import MediaClass
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import CONF_MAILBOX_NAME, DOMAIN, MEDIA_VIEW_URL
from .http import media_file_path

SIGN_EXPIRY = timedelta(hours=1)


async def async_get_media_source(hass: HomeAssistant) -> BrinnoMediaSource:
    """Set up the Brinno media source."""
    return BrinnoMediaSource(hass)


def _mime(filename: str) -> str:
    return "video/mp4" if filename.lower().endswith(".mp4") else "image/gif"


class BrinnoMediaSource(MediaSource):
    """Identifiers: "" (mailboxes) -> "<entry_id>" -> "<entry_id>/<file>"."""

    name = "Brinno"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    def _entries(self):
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]

    def _url(self, entry_id: str, filename: str) -> str:
        return async_sign_path(
            self.hass, f"{MEDIA_VIEW_URL}/{entry_id}/{filename}", SIGN_EXPIRY
        )

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        entry_id, _, filename = (item.identifier or "").partition("/")
        if not filename or media_file_path(self.hass, entry_id, filename) is None:
            raise Unresolvable(f"Unknown media item: {item.identifier}")
        return PlayMedia(self._url(entry_id, filename), _mime(filename))

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        identifier = item.identifier or ""
        if not identifier:
            return BrowseMediaSource(
                domain=DOMAIN,
                identifier="",
                media_class=MediaClass.DIRECTORY,
                media_content_type="",
                title=self.name,
                can_play=False,
                can_expand=True,
                children_media_class=MediaClass.DIRECTORY,
                children=[
                    BrowseMediaSource(
                        domain=DOMAIN,
                        identifier=entry.entry_id,
                        media_class=MediaClass.DIRECTORY,
                        media_content_type="",
                        title=entry.data[CONF_MAILBOX_NAME],
                        can_play=False,
                        can_expand=True,
                    )
                    for entry in self._entries()
                ],
            )

        entry_id = identifier.partition("/")[0]
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise Unresolvable(f"Unknown mailbox: {entry_id}")
        handler = entry.runtime_data.handler
        files = await self.hass.async_add_executor_job(handler.list_media)
        gifs = {name[:-4] for name in files if name.endswith(".gif")}

        children = []
        for name in files:
            base = name[:-4]
            if name.endswith(".gif") and f"{base}.mp4" in files:
                continue  # show one item per visit: the MP4, with its GIF as thumbnail
            thumb = f"{base}.gif" if base in gifs else None
            children.append(
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"{entry_id}/{name}",
                    media_class=MediaClass.VIDEO if name.endswith(".mp4") else MediaClass.IMAGE,
                    media_content_type=_mime(name),
                    title=base,
                    can_play=True,
                    can_expand=False,
                    thumbnail=self._url(entry_id, thumb) if thumb else None,
                )
            )
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=entry_id,
            media_class=MediaClass.DIRECTORY,
            media_content_type="",
            title=entry.data[CONF_MAILBOX_NAME],
            can_play=False,
            can_expand=True,
            children_media_class=MediaClass.VIDEO,
            children=children,
        )
