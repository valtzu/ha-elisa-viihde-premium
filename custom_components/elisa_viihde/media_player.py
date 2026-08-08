"""Media player entity for Elisa Viihde set-top boxes."""
from __future__ import annotations

import io

import requests
from PIL import Image

from homeassistant.components.media_player import (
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

# Deliberately read-only: no VOLUME_SET, no TURN_ON/TURN_OFF, no channel
# up/down. Live/CurrentContent/getInfo exposes a *readable* volume level,
# but nothing was ever tested confirming a working, verified set-and-read-
# back round trip for it, and per-request scope here is display only - not
# control. RemoteControl (where writable volume/keys would live) returns
# HTTP 503 unconditionally on this firmware, and no working power-on path
# exists either (RemoteControl, Wake-on-LAN and the DIAL app registry were
# all tested and ruled out).
SUPPORTED_FEATURES = (
    MediaPlayerEntityFeature.SELECT_SOURCE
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

    def update(self) -> None:
        """Poll the box for its current state."""
        if self._api.get_standby():
            self._attr_state = MediaPlayerState.OFF
            self._reset_playback_attrs()
            return

        self._attr_state = MediaPlayerState.PLAYING
        self._reset_playback_attrs()

        app = self._api.get_current_app()
        if app is not None and app.get("id") not in (None, "tv", "settings", "epg"):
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
            raw = await self.hass.async_add_executor_job(
                self._api.get_channel_logo_bytes, self._current_channel_id
            )
            if raw is not None:
                return await self.hass.async_add_executor_job(_pad_logo, raw)

        return None, None

    def select_source(self, source: str) -> None:
        """Launch one of the configured apps (e.g. Netflix, YouTube)."""
        self._api.open_app(source)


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
