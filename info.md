# Elisa Viihde (Netgem N7950) for Home Assistant

A Home Assistant custom integration for the **Elisa Viihde** set-top box
(Netgem N7950, firmware 8.4.x), configured entirely through the UI.

This is a personal fork of [korasinski/ha-netia](https://github.com/korasinski/ha-netia),
which targets the Netia-branded Netgem N7800. That integration doesn't work
correctly against Elisa's firmware, because Elisa's build doesn't implement
the `RemoteControl`, `EPG`, `NWT` or `PVR` services at all — they return
HTTP 503 unconditionally, box on or off. This fork removes everything that
depended on those instead of leaving it silently broken, and adds a real
config flow instead of YAML configuration.

**This fork is not intended to be merged upstream** — it's specifically for
Elisa's stripped-down firmware, not the fuller-featured Netia boxes the
original project supports.

## What works

- Live standby/on state (`Main/State/get`)
- Current channel or app as the media title
- Launching apps via the source list (`Applications/Lifecycle/open`) — only
  Netflix and YouTube are configured by default, since the DIAL app
  registry on this box only advertises those two
- UI-based setup (Settings → Devices & Services → Add Integration), no YAML

## What doesn't work (and why)

- **Volume** — no `getVolume` action exists anywhere in this firmware's
  working services (`Main`, `Live`, `Applications`). The only volume-related
  action found is a write-only `CurrentContent/setVolume`, with nothing to
  read the current level back.
- **Power on** — tested and ruled out three separate ways: the
  `RemoteControl` key-press service (503), Wake-on-LAN (broadcast and direct
  unicast to the box's MAC, no response), and the DIAL app registry (only
  exposes Netflix/YouTube, no power-related entry). If you need this, the
  practical workaround is an IR blaster replaying the physical remote.
- **EPG / program details, PVR/recordings** — same 503-for-everything
  situation as `RemoteControl`.

## Installation

Via HACS (custom repository):

1. HACS → Integrations → ⋮ → Custom repositories
2. Add `https://github.com/valtzu/ha-elisa-viihde-premium` as an Integration
3. Install, restart Home Assistant
4. Settings → Devices & Services → Add Integration → "Elisa Viihde"
5. Enter the box's IP address (port defaults to 8080)

## Configuration

Everything is set up through the config flow — no YAML required. The
launchable app list can be changed later via the integration's
**Configure** option (comma-separated app names, defaults to
`Netflix, YouTube`).

---

> Original project: [korasinski/ha-netia](https://github.com/korasinski/ha-netia).
> Trademarks (Elisa, Netgem, Netflix, YouTube) belong to their respective owners.
