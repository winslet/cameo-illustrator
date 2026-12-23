<img src="docs/cameo-illustrator-logo.png" width="150">

# Cameo Plugin for Illustrator and VectorCraft

Send artwork from Adobe Illustrator or
[VectorCraft](https://getartcraft.com/apps/vectorcraft) straight to a Silhouette
cutting machine - no Silhouette Studio round-trip, no export step.

<img src="docs/screenshot-1.png" width="300"> <img src="docs/screenshot-2.png" width="300">

> **Status: Help needed to test with real hardware.** The full pipeline works end to end in simulation and
> is covered by tests, but it has not yet been run against a physical cutter.
> Treat the first real cut as a calibration exercise — see
> [Before your first real cut](#before-your-first-real-cut). VectorCraft support
> has been tried against VectorCraft 0.27.0 on Linux, not yet on a Mac.

[![CI](https://github.com/winslet/cameo-illustrator/actions/workflows/ci.yml/badge.svg)](https://github.com/winslet/cameo-illustrator/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/winslet/cameo-illustrator?include_prereleases&sort=semver)](https://github.com/winslet/cameo-illustrator/releases)
[![Licence: GPL-2.0](https://img.shields.io/badge/licence-GPL--2.0-blue.svg)](LICENSE)
[![Machines supported](https://img.shields.io/badge/machines-19-brightgreen)](#supported-devices)

## Key features

- **Cut straight from Illustrator or VectorCraft.** No exporting, no Studio
  round-trip.
- **19 machines supported** — Cameo 1–5 (including Plus, Pro and Alpha),
  Cameo Pro MK-II, Portrait 1–4, Craft Robo and Silhouette SD. See
  [Supported devices](#supported-devices).
- **Honest preview.** *Preview* decodes the actual command stream the machine
  would receive and draws it back as geometry, so you see what the cutter will
  do, not an approximation of it. Preview never moves the machine.
- **Material presets from the driver's own table** — picking a material sets
  pressure and speed on the machine, and the swatch shows the blade cap
  Silhouette recommends.
- **Your artwork is never modified**, and you don't need to outline your text
  first.
- **Nothing is silently dropped.** Anything that can't be cut is listed in the
  panel rather than quietly skipped, and *Send* stops to warn you if part of the
  design is outside the cutting area.
- **Mirror** flips a design for heat-transfer vinyl without touching your
  artwork.
- **Your settings are remembered** — speed, pressure, depth, passes and mirror
  for each material, and tool holder, offsets and mat once.
- **Bounding box only** traces just the outline of your design — a cheap sanity
  check on scrap before committing an expensive sheet.
- **Cut without a mat** reorders cuts so the material isn't pulled apart by a cut
  upstream of where the blade still has to travel.
- **Dry run** simulates a job end to end without moving the cutter.
- **No Homebrew, no `pip`, no `libusb` install.** Everything the panel needs is
  bundled.

## Installing

Both need macOS 11 or newer and any Python 3.9+ on your Mac.

### Illustrator

Needs Illustrator 2020 (24.0) or newer.

1. Download the `.zxp` extension from the
   [latest release](https://github.com/winslet/cameo-illustrator/releases).
2. Install it with a ZXP installer such as
   [ZXP Installer](https://zxpinstaller.com).
3. Quit Illustrator completely, reopen it, and choose
   **Window → Extensions → Send to Silhouette**.

Full step-by-step instructions, including troubleshooting and uninstalling, are
in **[INSTALL.md](INSTALL.md)**. Everything else the panel needs is inside the
`.zxp`.

### VectorCraft

Needs VectorCraft 0.26 or newer and a current web browser. VectorCraft has no
extension panels, so the same panel opens in your browser and reads the drawing
from the running app.

1. Get the helper. Releases after 0.1.0 include
   `cameo-vectorcraft-<version>.zip`: download it from the
   [latest release](https://github.com/winslet/cameo-illustrator/releases) and
   unzip it. Until there is one, run it from a checkout:

   ```bash
   git clone https://github.com/winslet/cameo-illustrator.git
   cd cameo-illustrator
   scripts/vendor-pydeps.sh
   ```

2. In VectorCraft, open **Edit → Preferences → AI Integrations** and turn on
   **Let AI agents use this window**. It is off until you turn it on — see
   [what that setting allows](#what-that-setting-allows).
3. Open your drawing, then double-click **Send to Silhouette.command** (in a
   checkout, `vectorcraft/send-to-silhouette.command`). If macOS blocks it the
   first time, allow it under **System Settings → Privacy & Security** (on macOS
   14 and older, right-click the file and choose **Open**).
4. A Terminal window opens, which is the helper, and the panel opens in your
   browser. Closing the panel's tab stops both.

## How to use

1. Connect your Silhouette by USB and switch it on. The panel header shows the
   model with a green dot when it finds one.
2. Select the paths you want to cut. With nothing selected, the whole artboard is
   used.
3. Pick a material. This sets pressure and speed on the machine; the swatch shows
   the recommended blade cap. Those two sliders follow the preset until you move
   one, and **Use preset** puts it back. Their ends are the limits of your cutter.

   **Blade depth** is left as it is unless you move its slider. It can only be set
   for an AutoBlade in tool holder 1, on a Cameo 3 or newer or a Portrait 3 or 4,
   and the panel says when it could not be. A Cameo 3 cannot tell which blade is
   loaded, so move that slider only with an AutoBlade in.
4. Press **Preview** to see exactly what the machine would cut, decoded back from
   the command stream it would receive, with its size in millimetres. **Esc**
   closes it.
5. Press **Send to Silhouette**. If part of the design falls outside the cutting
   area, nothing moves and the panel says so; press Send again to cut only what
   fits.

Tick **Mirror** for heat-transfer vinyl, which is cut face down and back to front.

### What gets cut

Paths, compound paths and groups cut directly, and text is outlined for you.
Guides are skipped, as is anything hidden or locked — including artwork that only
inherits that state from a hidden or locked **layer**. With nothing selected,
shapes parked entirely outside the artboard are left out too; select them to cut
them.

Placed images, symbols, blends and envelopes cannot be cut and are reported in the
panel rather than silently dropped. Expand them first (**Object → Expand**).

Clipping masks are ignored: everything inside a clipped group is cut, not just the
visible part.

### Before your first real cut

The first cut on a real machine is the one thing simulation cannot stand in for.

1. Cut a **10 mm calibration square** on scrap and measure it. This is what catches
   unit and scaling errors.
2. Run **Bounding box only** on a real design with the blade removed or pressure at 1.
3. Then cut for real.

Placement is worth checking too. The driver offsets designs by each machine's
physical media margins, which differ per model — an original Cameo shifts 9 mm
across, the Cameo 5 family 6 mm the other way. The panel tells you when your model
does this, and the Offset X and Y fields correct it.

## Differences in VectorCraft

It cuts by the same rules as in Illustrator, with these differences:

- Text is read by selecting each text object for a moment and plotting it, then
  your own selection is put back. The document itself is not changed.
- Text inside a clipping mask is trimmed to the mask.
- Compound shapes have to be expanded first, like other live objects.
- Print and cut registration marks are not searched for.

VectorCraft also has its own **File → Cut…**, which is the one to use for print
and cut or for another brand of cutter. This panel is for cutting through the
inkscape-silhouette driver, with its material presets, matless cutting and a
preview decoded from the command stream; it also outlines your text for you.

### What that setting allows

**Let AI agents use this window** is VectorCraft's door for AI agents: while it is
on, any program running as you can find VectorCraft's token and drive the open
window. Turn it off afterwards if that matters to you. The panel's own server
answers only on this computer (127.0.0.1), needs a secret made fresh at each
start, and stops when you close the tab.

### Portable VectorCraft and Linux

A portable VectorCraft keeps its settings beside the app: start the helper with
`--settings-dir /path/to/VectorCraftData`. On Linux, run
`scripts/vendor-pydeps.sh` and then `vectorcraft/send-to-silhouette.command` from
a checkout; the cutter also needs a udev rule, and this is untested. Windows is
not supported.

## Supported devices

All 19 machines below are driven by the vendored
[inkscape-silhouette][upstream] driver and covered by per-model wire-protocol
snapshot tests, so the exact byte stream each one receives is pinned in CI.

**Functional testing on physical hardware required** The table below is what a
[device report](https://github.com/winslet/cameo-illustrator/issues/new?template=device-report.yml)
fills in — whether it worked or not.

Legend: ✅ confirmed on hardware · ⚠️ reported with issues · ⚪ not yet reported

| Machine | Cut width | Tested | Notes |
| --- | --- | --- | --- |
| Silhouette Cameo | 304 mm | ⚪ | Shifts designs 9 mm across, 1 mm down |
| Silhouette Cameo 2 | 304 mm | ⚪ | |
| Silhouette Cameo 3 | 304.8 mm | ⚪ | |
| Silhouette Cameo 4 | 304.8 mm | ⚪ | |
| Silhouette Cameo 4 Plus | 372 mm | ⚪ | |
| Silhouette Cameo 4 Pro | 600 mm | ⚪ | |
| Silhouette Cameo 5 | 330.2 mm | ⚪ | Shifts designs 6 mm the other way |
| Silhouette Cameo 5 Plus | 372 mm | ⚪ | |
| Silhouette Cameo 5 Alpha | 330.2 mm | ⚪ | Shifts 6 mm; higher max pressure (40) |
| Silhouette Cameo 5 Alpha Plus | 372 mm | ⚪ | Shifts 6 mm; higher max pressure (40) |
| Silhouette Cameo Pro MK-II | 609 mm | ⚪ | |
| Silhouette Portrait | 206 mm | ⚪ | |
| Silhouette Portrait 2 | 203 mm | ⚪ | |
| Silhouette Portrait 3 | 203 mm | ⚪ | |
| Silhouette Portrait 4 | 216 mm | ⚪ | |
| Craft Robo CC200-20 | 200 mm | ⚪ | |
| Craft Robo CC300-20 | not recorded | ⚪ | Legacy; no registration-mark support |
| Silhouette SD 1 | not recorded | ⚪ | Legacy; no registration-mark support |
| Silhouette SD 2 | not recorded | ⚪ | Legacy; no registration-mark support |

Cut widths and margins come from the driver's own device table; "not recorded"
means the driver does not carry a width for that model.

## Limitations

- **macOS only for now** (VectorCraft on Linux is
  [untested](#portable-vectorcraft-and-linux)). The transport layer is structured
  for Windows, but Windows needs care: the usual approach there replaces the
  driver with Zadig, which breaks Silhouette Studio until reverted. The better
  path is to talk through `usbprint.sys` directly, avoiding the swap — designed
  for, not built.
- **No Print & Cut.** Registration-mark sensing is supported by the underlying
  driver but not yet wired up in the panel. VectorCraft users can use its own
  **File → Cut…** for that.
- **No Bluetooth.** The driver supports it on Linux and Windows; macOS lacks the
  Python RFCOMM socket support it relies on.

## Contributing

Contributions are very welcome — see **[CONTRIBUTING.md](CONTRIBUTING.md)**, and
**[docs/development.md](docs/development.md)** for the architecture and the
developer workflow.

The single most useful thing you can contribute is a
[device report](https://github.com/winslet/cameo-illustrator/issues/new?template=device-report.yml),
whether it worked or not. This supports 19 machines that no one person owns, so
a confirmed "Portrait 3 cuts correctly" genuinely helps.

## Licence

**GPL-2.0.** This project vendors GPL-2.0 code from
[fablabnbg/inkscape-silhouette][upstream], so the combined work is GPL-2.0. See
[`LICENSE`](LICENSE).

Enormous credit to the inkscape-silhouette maintainers — the hard part of this
problem is theirs, solved years ago.

[upstream]: https://github.com/fablabnbg/inkscape-silhouette
