"""Media player entity for Elisa Viihde set-top boxes."""
from __future__ import annotations

import io
from typing import Any

import requests
from PIL import Image

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaClass,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.dt import utcnow

from .api import ElisaViihdeApi
from .const import DOMAIN

SUPPORTED_FEATURES = (
    MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.BROWSE_MEDIA
    | MediaPlayerEntityFeature.PLAY_MEDIA
)

# The channel logo endpoint always returns a fixed 100x60 PNG (confirmed: no
# width/height/size query param changes it). Home Assistant's media card
# stretches media_image_url to fill a much larger, differently-proportioned
# box with `background-size: cover`, which crops the tiny logo badly. We pad
# it onto a canvas of this size instead of serving it raw, so the full logo
# stays visible (still small, since the source has no more detail to give).
LOGO_CANVAS_SIZE = (320, 180)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the media player from a config entry."""
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ElisaViihdeMediaPlayer(entry, data["api"], data["apps"])])


class ElisaViihdeMediaPlayer(MediaPlayerEntity):
    """Representation of an Elisa Viihde set-top box."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_supported_features = SUPPORTED_FEATURES

    def __init__(self, entry: ConfigEntry, api: ElisaViihdeApi, apps: list[str]) -> None:
        self._entry = entry
        self._api = api
        self._apps = apps
        self._attr_unique_id = entry.unique_id or entry.entry_id
        self._attr_source_list = list(apps)
        self._channel_ids: dict[str, str] = {}
        self._channel_titles: dict[str, str] = {}
        self._current_channel_id: str | None = None
        self._poster_url: str | None = None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name="Elisa Viihde",
            manufacturer="Netgem",
            model="N7950",
        )

    def _reset_playback_attrs(self) -> None:
        self._attr_media_title = None
        self._attr_media_content_type = None
        self._attr_media_image_url = None
        self._attr_media_channel = None
        self._attr_media_duration = None
        self._attr_media_position = None
        self._attr_media_position_updated_at = None
        self._attr_volume_level = None
        self._attr_source = None
        self._current_channel_id = None
        self._poster_url = None

    def _load_channels(self) -> None:
        if self._channel_ids:
            return
        channels = sorted(self._api.get_channel_list(), key=lambda c: c["zap"])
        self._channel_ids = {c["name"]: c["id"] for c in channels}
        for channel in channels:
            self._channel_titles.setdefault(
                channel["id"], f'{channel["zap"]} {channel["name"]}'
            )
        self._attr_source_list = list(dict.fromkeys([*self._apps, *self._channel_ids]))

    def update(self) -> None:
        """Poll the box for its current state."""
        if self._api.get_standby():
            self._attr_state = MediaPlayerState.OFF
            self._reset_playback_attrs()
            return

        self._attr_state = MediaPlayerState.PLAYING
        self._reset_playback_attrs()
        self._load_channels()

        app = self._api.get_current_app()
        if (
            app is not None
            and app.get("name")
            and app.get("id") not in ("tv", "settings", "epg")
        ):
            self._attr_media_title = app.get("name")
            self._attr_media_content_type = MediaType.APP
            self._attr_source = next(
                (a for a in self._apps if a.lower() == str(app.get("name")).lower()),
                None,
            )
            return

        info = self._api.get_current_content_info()
        live = (info or {}).get("info") or {}
        event = live.get("event")
        channel = (info or {}).get("channel") or self._api.get_current_channel()

        volume = live.get("volume")
        if isinstance(volume, (int, float)):
            self._attr_volume_level = max(0.0, min(1.0, volume / 100))

        self._attr_media_channel = channel.get("name") if channel else None
        self._attr_media_content_type = MediaType.CHANNEL
        self._attr_source = self._attr_media_channel

        if event:
            self._attr_media_title = event.get("name")
            self._attr_media_duration = event.get("duration")
            start_time = event.get("startTime")
            timestamp = (info or {}).get("timestamp")
            if start_time is not None and timestamp is not None:
                self._attr_media_position = max(0, int(timestamp / 1000) - start_time)
                self._attr_media_position_updated_at = utcnow()

            icon = event.get("icon")
            if icon:
                # Elisa's own CDN, not the box. Home Assistant's frontend
                # doesn't consistently honor media_image_remotely_accessible
                # across every dashboard surface (the Areas view in
                # particular always hits our own proxy regardless), so we
                # fetch this server-side too rather than relying on the
                # browser reaching it directly.
                self._attr_media_image_url = icon
                self._poster_url = icon
                return

        # No program info or no poster for it: fall back to the local,
        # letterboxed channel logo via async_get_media_image() below.
        if channel:
            self._attr_media_title = self._attr_media_title or channel.get("name")
            self._current_channel_id = channel.get("id")
            self._attr_media_image_url = self._api.channel_logo_url(channel["id"])

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        """Serve program poster or channel logo, fetched server-side."""
        if self._poster_url:
            return await self.hass.async_add_executor_job(
                _fetch_raw, self._poster_url
            )

        if self._current_channel_id:
            return await self._async_get_channel_logo(self._current_channel_id)

        return None, None

    async def _async_get_channel_logo(
        self, channel_id: str
    ) -> tuple[bytes | None, str | None]:
        raw = await self.hass.async_add_executor_job(
            self._api.get_channel_logo_bytes, channel_id
        )
        if raw is None:
            return None, None
        return await self.hass.async_add_executor_job(_pad_logo, raw)

    def select_source(self, source: str) -> None:
        """Tune to a channel or launch one of the configured apps."""
        if source in self._apps or source not in self._channel_ids:
            self._api.open_app(source)
        else:
            self._api.zap(self._channel_ids[source])

    async def async_browse_media(
        self,
        media_content_type: str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """List the channels with their logos."""
        await self.hass.async_add_executor_job(self._load_channels)
        return BrowseMedia(
            title="Channels",
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.CHANNELS,
            media_content_id="channels",
            can_play=False,
            can_expand=True,
            children_media_class=MediaClass.CHANNEL,
            children=[
                BrowseMedia(
                    title=title,
                    media_class=MediaClass.CHANNEL,
                    media_content_type=MediaType.CHANNEL,
                    media_content_id=channel_id,
                    can_play=True,
                    can_expand=False,
                    thumbnail=self.get_browse_image_url(
                        MediaType.CHANNEL, channel_id
                    ),
                )
                for channel_id, title in self._channel_titles.items()
            ],
        )

    async def async_get_browse_image(
        self,
        media_content_type: str,
        media_content_id: str,
        media_image_id: str | None = None,
    ) -> tuple[bytes | None, str | None]:
        """Serve a channel logo for the media browser."""
        return await self._async_get_channel_logo(media_content_id)

    def play_media(self, media_type: str, media_id: str, **kwargs: Any) -> None:
        """Tune to a channel picked in the media browser."""
        if media_type == MediaType.CHANNEL:
            self._api.zap(media_id)

    def media_next_track(self) -> None:
        """Switch to the next channel."""
        self._zap_relative(1)

    def media_previous_track(self) -> None:
        """Switch to the previous channel."""
        self._zap_relative(-1)

    def _zap_relative(self, step: int) -> None:
        self._load_channels()
        current = self._api.get_current_channel()
        ids = list(self._channel_ids.values())
        if current is None or current.get("id") not in ids:
            return
        self._api.zap(ids[(ids.index(current["id"]) + step) % len(ids)])


def _fetch_raw(url: str) -> tuple[bytes | None, str | None]:
    """Fetch an image URL as-is (used for the CDN poster - already a decent size/ratio)."""
    try:
        response = requests.get(url, timeout=10)
    except requests.exceptions.RequestException:
        return None, None
    if response.status_code != 200:
        return None, None
    return response.content, response.headers.get("Content-Type", "image/jpeg")


def _pad_logo(raw: bytes) -> tuple[bytes, str]:
    """Center a logo on a transparent canvas so it isn't cropped by cover-fit."""
    logo = Image.open(io.BytesIO(raw)).convert("RGBA")
    canvas = Image.new("RGBA", LOGO_CANVAS_SIZE, (0, 0, 0, 0))
    x = (LOGO_CANVAS_SIZE[0] - logo.width) // 2
    y = (LOGO_CANVAS_SIZE[1] - logo.height) // 2
    canvas.paste(logo, (x, y), logo)

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue(), "image/png"
