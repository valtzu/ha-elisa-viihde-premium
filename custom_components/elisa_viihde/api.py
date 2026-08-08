"""API client for Elisa Viihde (Netgem-based) set-top boxes.

Vendored and heavily trimmed from https://github.com/korasinski/pyNetia,
which targets a Netia-branded Netgem N7800. Elisa's N7950 firmware does
not implement the RemoteControl, EPG, NWT or PVR services at all (they
return HTTP 503 regardless of power state), so everything that depended
on those - volume, key-press remote control, EPG program details - has
been removed rather than left as dead, silently-failing code.
"""
from __future__ import annotations

import logging
from urllib.parse import quote

import requests

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 10

URL_INFO = "/Main/Info/get"
URL_STATE = "/Main/State/get"

URL_CHANNEL_LIST = "/Live/Channels/getList"
URL_CHANNEL_CURRENT = "/Live/Channels/getCurrent"
URL_CHANNEL_ZAP = "/Live/Channels/zap"
URL_CHANNEL_LOGO = "/Live/Channels/getLogo"
URL_CURRENT_CONTENT_INFO = "/Live/CurrentContent/getInfo"

URL_APPLICATION_LIST = "/Applications/State/get"
URL_APPLICATION_OPEN = "/Applications/Lifecycle/open"


class ElisaViihdeApiError(Exception):
    """Raised when the box can't be reached or returns something unexpected."""


class ElisaViihdeApi:
    """Minimal client for the local HTTP API exposed by Elisa Viihde boxes."""

    def __init__(self, host: str, port: int = 8080) -> None:
        self._host = host
        self._port = port
        self._url = f"http://{host}:{port}"

    def _get(self, path: str, params: dict | None = None):
        try:
            response = requests.get(
                f"{self._url}{path}", params=params, timeout=TIMEOUT
            )
        except requests.exceptions.RequestException as err:
            _LOGGER.debug("Request to %s%s failed: %s", self._url, path, err)
            return None

        if response.status_code != 200:
            _LOGGER.debug(
                "Request to %s%s returned HTTP %s", self._url, path, response.status_code
            )
            return None

        try:
            return response.json()
        except ValueError:
            _LOGGER.debug("Non-JSON response from %s%s", self._url, path)
            return None

    def get_info(self) -> dict | None:
        """Return {'mac': ...}. Used as a connectivity/validation check."""
        return self._get(URL_INFO)

    def get_standby(self) -> bool:
        """Return True if the box is in standby (i.e. "off")."""
        state = self._get(URL_STATE)
        if state is None:
            # Unreachable is treated the same as "off" for display purposes.
            return True
        return bool(state.get("standby", True))

    def get_current_channel(self) -> dict | None:
        """Return {'id', 'zap', 'name', 'rec'} for the channel currently tuned."""
        return self._get(URL_CHANNEL_CURRENT)

    def get_channel_list(self) -> list[dict]:
        """Return the full channel list as provisioned on this box."""
        return self._get(URL_CHANNEL_LIST) or []

    def zap(self, channel_id: str) -> None:
        """Switch the live channel."""
        self._get(URL_CHANNEL_ZAP, params={"channelId": channel_id})

    def channel_logo_url(self, channel_id: str) -> str:
        """Return the URL for a channel's logo (confirmed: real PNG, 100x60)."""
        return f"{self._url}{URL_CHANNEL_LOGO}?channelId={quote(channel_id)}"

    def get_channel_logo_bytes(self, channel_id: str) -> bytes | None:
        """Fetch the raw logo PNG. Always 100x60 - no size parameter exists."""
        try:
            response = requests.get(
                self.channel_logo_url(channel_id), timeout=TIMEOUT
            )
        except requests.exceptions.RequestException:
            return None
        if response.status_code != 200:
            return None
        return response.content

    def get_current_content_info(self) -> dict | None:
        """Return rich info on whatever's currently playing.

        Undocumented in the SCPD action list beyond a bare action name, but
        confirmed to return, for live TV: current volume (read-only - no
        matching set-and-verify round trip attempted, this is display only),
        the current program (title, description, start/end time, credits,
        a CDN-hosted poster under 'icon'), and the tuned channel.
        """
        return self._get(URL_CURRENT_CONTENT_INFO)

    def get_current_app(self) -> dict | None:
        """Return the currently-running app, or None if on live TV."""
        apps = self._get(URL_APPLICATION_LIST)
        if not apps:
            return None
        for app in apps:
            if app.get("current"):
                return app
        return None

    def open_app(self, app_id: str) -> None:
        """Launch an app (e.g. 'netflix', 'youtube')."""
        self._get(URL_APPLICATION_OPEN, params={"appId": app_id})
