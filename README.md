<img src="src/photoframe/static/photoframe.svg" width="96" height="96" alt="Photoframe: a mountain photograph emerging from ink pixels">

# Photoframe

Software updates: see the [managed web updater and one-time migration guide](docs/managed-updates.md).
Managed release installation requires the signing setup described there; existing source installs
continue to work without it.

[![Tests](https://github.com/mravalanche/photoframe/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mravalanche/photoframe/actions/workflows/tests.yml?query=branch%3Amain)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](https://github.com/mravalanche/photoframe/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Latest release](https://img.shields.io/github/v/release/mravalanche/photoframe?display_name=tag&sort=semver)](https://github.com/mravalanche/photoframe/releases/latest)

Photoframe is a local-first web application for running a provider-backed digital photo frame.
It connects to Immich, selects and filters an album for the installed display, prepares images at
the panel's native resolution, and drives supported Pimoroni Inky hardware. A built-in simulator
makes the complete setup flow usable before hardware is connected.

Use the [documentation index](docs/README.md) to find setup, troubleshooting, updates,
architecture, interface conventions, and contributor guidance.

## Prerequisites

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- An Immich server and an API key with album and asset read access
- Optional: a supported Pimoroni Inky display on Raspberry Pi

## Install and run

```powershell
uv sync
uv run photoframe
```

Open <http://127.0.0.1:8000> on the same device. Photoframe initially uses HTTP, port `8000`, and
the local-only `127.0.0.1` listener. Application data defaults to `./data`; set
`PHOTOFRAME_DATA_DIR` before startup only when a different data location is required.

On a Raspberry Pi, one command installs any missing `uv` and UFW prerequisites, the locked
application with Inky support, and its boot-started systemd service:

```bash
sudo bash ./scripts/install.sh
```

Normal installs retain the secure local-only defaults. For a Pi with no browser or keyboard, use:

```bash
sudo bash ./scripts/install.sh --headless --enable-ufw
```

Headless mode persists LAN access, HTTPS with an automatically generated local certificate, and
port `8123`; the firewall rule defaults to directly connected IPv4 subnets. Before enabling UFW,
the installer allows SSH on port `22` so the current remote session remains recoverable. Omit
`--enable-ufw` to leave an inactive firewall inactive, or use `--ssh-port` for a nonstandard SSH
port. See [Raspberry Pi and systemd](PROJECT.md#raspberry-pi-and-systemd) for service users,
firewall reach, trust warnings, and all installer options.

## First use

1. Open **Settings → Photo provider**, enter the Immich server root URL and API key, then save and verify.
2. Under **Album**, refresh the available albums and choose one.
3. Under **Schedule & orientation**, choose orientation, rotation and photo order.
   Configure the physical display separately under **Settings → Display hardware**.
4. Open **Photos** and preview a photo. Choose its framing, then use **Show now** to update the frame or
   **Start rotation here** to change where rotation resumes.
5. If another device on the local network needs access, open **Settings → Advanced & recovery** and
   configure the listener before saving.

The API key is stored locally and is never rendered back into the browser. Native display width
and height must both be known before an image can be rendered; supported Inky hardware is detected
at startup when possible.
Changing the Immich server requires a new API key. Changing either the server or key clears the
selected album, hidden-photo choices and local photo cache so another account cannot reuse them.

In **Photos**, the mosaic keeps portrait and landscape thumbnails uncropped. The green
edge marks **Fill** and amber marks **Whole**. The corner icons match the key above the
gallery. Open a photo to preview the actual frame crop or choose a whole-photo background
(Soft photo, Colour wash, White or Black). Use **Photo layouts → Set all layouts** to
apply a choice across the album.

On **Frame**, choose **Keep this photo** to pause automatic changes for 1, 6 or 24 hours,
until a date and time in the frame’s timezone, or until you choose **Resume rotation**.
The pause survives restarts. **Next photo**, **Show now** and the display buttons replace
the photo without ending the pause. When rotation resumes, the frame waits for its next
scheduled change and skips missed updates.

On a supported Inky Impression, press **A** for the next photo, **B** for the previous
photo or **C** for a random photo. **D** starts off. Change any assignment in
**Settings → Display hardware → Display buttons**. Presses while the frame is busy
are ignored. [Display button support](PROJECT.md#display-buttons) covers compatible
panels and troubleshooting.

Frame updates and album preparation appear in a pinned activity bar, including the initial
library load and **Refresh photos & thumbnails**. The bar shows the current phase and the number
of matching photos prepared for the frame, downloading and checking images as needed.
**Cancel loading** stops preparation after the current photo request finishes. You can also choose
a different album while preparation runs; the latest confirmed choice replaces the pending job.
The current album and displayed photo remain unchanged until the new album is ready. Reopening
the page reconnects to the running job. Other settings changes wait until preparation finishes.

To limit memory use on the frame, Immich responses are capped at 32 MiB and albums at 20,000
assets. Large JPEGs are downsampled before decoding; images that still exceed the decoding limit
use the provider preview when available. Unsupported images are excluded from the frame's photo
list.
Photo and album thumbnails request Immich's smaller thumbnail rendition. The displayed-photo fallback
and HEIC render fallback continue to use the larger preview rendition.

## Basic configuration

Portrait and square photos appear in the photo browser. Choose **Show whole photo** to keep the
full image, with a soft photo, colour, white or black background. **Fill frame** crops the edges.
Photos use the default layout automatically, including photos of a different orientation.
Save individual framing to override the default; **Show now** updates the physical frame immediately.
These choices do not change the original in Immich.

Under **Default photo layout**, choose how photos without saved framing should appear. The
default applies to existing and newly added photos without changing individual saved choices.
Open **Photo layouts** below the photo browser to see each photo's layout and whether it follows
the native orientation, uses default framing, has custom framing, or is unavailable. Its bulk layout
control can apply one layout to the whole album, replacing custom layouts while preserving hidden photos.

Frame, Photos and Settings are the main navigation destinations. Software updates lives inside
Settings. Preview and framing controls open in a dialog without returning to the top of the page.
Software updates also has an Advanced release chooser for published versions in the selected channel.
Selected versions must pass signature, compatibility and upgrade checks; existing updater helpers
explain when an administrator upgrade is needed to enable this option. See the
[managed updater guide](docs/managed-updates.md#advanced-release-selection).

**Hide from this frame** removes a photo from rotation without deleting it from Immich. Use
**Undo** or restore it from **Hidden from this frame**. A hidden photo already on the frame stays visible
until the next update.

On **Frame**, the date beneath **On frame** comes from Immich. **Photo details** shows the available
time, camera and dimensions for the last photo that successfully reached the frame. In **Frame
settings → Photo information**, enable **Show photo location** to see Immich's place name and
recorded coordinates. The setting starts off. When enabled, location is visible to any client that
can reach this Photoframe. For GPS coordinates in map coverage, **Load map** opens a map inside the
details dialog. OpenFreeMap receives requests for the area you're viewing. Place names and
coordinates remain available without internet. The physical display continues to show the photo.

For interval schedules, choose a common duration with the slider or an exact duration from
30 seconds to 30 days with **Custom interval**. Daily and weekly schedules are still available.

**Settings → Advanced & recovery** controls the web listener:

- **This device only** binds to `127.0.0.1`.
- **Devices on my local network** binds to `0.0.0.0`; connect using the frame's LAN IP address.
- The listening port accepts values from `1` to `65535`.
- HTTP is the default. HTTPS can use an automatically generated local certificate or an explicitly
  supplied matching, unencrypted PEM certificate and private key.

Changing the active endpoint requires confirmation. Photoframe restarts its web server after the
response is sent, so reconnect at the address shown in the preview. `0.0.0.0` is a bind address,
not a browser address, and `localhost` does not reach the frame from another device.

**Settings → Advanced & recovery → Activity & diagnostics** shows recent failures and
app events, retained across restarts, with a downloadable log. See
[diagnostics and connectivity](docs/diagnostics.md) for retention, troubleshooting,
and Raspberry Pi Wi-Fi recovery considerations.

## Security note

Photoframe has no application login or user authentication. LAN binding is intended only for a
local network you control; do not forward the configured port from an internet-facing router. HTTPS
encrypts traffic but does not add authentication. The automatic local certificate is not trusted
by browsers automatically, so each client must accept it or be configured to trust it. See
[Security model and limitations](PROJECT.md#security-model-and-limitations) before enabling LAN
access.

## Branding and interface

The Photoframe mark shows a photograph being inked into existence, square by square, on an
e-ink display. Its spruce and warm-paper colours come from the application's light and dark themes.
The [editable SVG](src/photoframe/static/photoframe.svg) is the source for the app logo,
browser favicons, and Android/iOS home-screen icons.

See the [design system](docs/ui-v2-design-system.md) for theme tokens, shared components,
icon generation instructions, and screenshots at app and favicon sizes. Node tooling is needed
only to rebuild these checked-in assets; the installed app serves them locally.

## Tests

```powershell
uv sync --all-groups
uv run poe typecheck
uv run poe check-fast
uv run poe pre-commit
uv run poe check
```

`check-fast` is the deterministic offline gate. `pre-commit` runs the repository hooks, including
secret detection. `check` is the complete pre-push gate and also performs the installed-dependency
vulnerability audit, which needs current advisory data.

## Roadmap

See the prioritized checkbox-style [Roadmap](PROJECT.md#roadmap).

## License

Photoframe is free software licensed under the
[GNU Affero General Public License v3.0 or later](LICENSE).

Copyright © 2026 mravalanche
