"""Media player entity for Elisa Viihde set-top boxes."""
from __future__ import annotations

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

from .api import ElisaViihdeApi
from .const import DOMAIN

# No volume support: this firmware's RemoteControl service (which is where
# volume would live) returns HTTP 503 unconditionally - it's not implemented
# on Elisa's build, not just temporarily unavailable. No power on/off either:
# RemoteControl, Wake-on-LAN and the DIAL app registry were all confirmed to
# have no way of waking the box from standby over the network.
SUPPORTED_FEATURES = (
    MediaPlayerEntityFeature.SELECT_SOURCE
)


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
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name="Elisa Viihde",
            manufacturer="Netgem",
            model="N7950",
        )

    def update(self) -> None:
        """Poll the box for its current state."""
        if self._api.get_standby():
            self._attr_state = MediaPlayerState.OFF
            self._attr_media_title = None
            self._attr_media_content_type = None
            self._attr_media_image_url = None
            self._attr_source = None
            return

        self._attr_state = MediaPlayerState.PLAYING

        app = self._api.get_current_app()
        if app is not None and app.get("id") not in (None, "tv", "settings", "epg"):
            self._attr_media_title = app.get("name")
            self._attr_media_content_type = MediaType.APP
            self._attr_media_image_url = None
            self._attr_source = next(
                (a for a in self._apps if a.lower() == str(app.get("name")).lower()),
                None,
            )
            return

        channel = self._api.get_current_channel()
        self._attr_media_title = channel.get("name") if channel else None
        self._attr_media_content_type = MediaType.CHANNEL if channel else None
        self._attr_media_image_url = (
            self._api.channel_logo_url(channel["id"]) if channel else None
        )
        self._attr_source = None

    def select_source(self, source: str) -> None:
        """Launch one of the configured apps (e.g. Netflix, YouTube)."""
        self._api.open_app(source)
