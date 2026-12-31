<img src="src/photoframe/static/photoframe.svg" width="96" height="96" alt="Photoframe: a mountain photograph emerging from ink pixels">

# Photoframe

[![Tests](https://github.com/mravalanche/photoframe/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mravalanche/photoframe/actions/workflows/tests.yml?query=branch%3Amain)
[![Latest release](https://img.shields.io/github/v/release/mravalanche/photoframe?display_name=tag&sort=semver)](https://github.com/mravalanche/photoframe/releases/latest)

Photoframe turns one or more Immich albums into a rotating photo frame on a Raspberry Pi with a
supported Pimoroni Inky e-paper display. Set the schedule, preview the panel crop, and
keep a favourite photo on display from the web interface. You can start on a computer
with the simulated display.

<img src="docs/images/ui-v2-frame-mobile.png" width="280" alt="Photoframe's Frame page on a phone, showing a demo photo and rotation controls">

## Install and run

On a computer with Git, Python 3.12 or newer, and [uv](https://docs.astral.sh/uv/), run:

```sh
git clone https://github.com/mravalanche/photoframe.git
cd photoframe
uv sync --locked --no-dev
uv run --no-sync photoframe
```

Open <http://127.0.0.1:8000> on that computer. The **Frame** page should load even
before you connect Immich. Photoframe stores its state in `./data` by default. To
try it with sample photos, use the [standalone demo](docs/gallery-testing.md).

For a boot-started service and real Inky output, follow the
[Raspberry Pi installation guide](docs/operations.md#raspberry-pi-and-systemd).
Photoframe has no application login. Read the [network security guidance](docs/operations.md#security-model-and-limitations)
before letting other devices connect.

## Show your first photo

1. In **Settings → Photo provider**, enter your Immich server root URL and an API
   key with album and asset read access. Choose **Save & verify** and check that
   the connection shows **Connected**.
2. In **Settings → Display hardware**, choose **Simulated display** and select
   **Save hardware settings** if you are trying it without a panel. The simulator
   defaults to 800 × 480 pixels. On a Pi, check that auto-detection found the
   panel and its dimensions.
3. In **Frame → Frame settings → Albums**, choose **Refresh albums**, select one
   with photos, and confirm with **Use album**. Wait for preparation to finish.
4. In **Photos**, open a thumbnail and choose **Show now**. On **Frame**,
   confirm the photo appears under **On frame**. Set automatic rotation in
   **Frame settings → Schedule & orientation**.

## Guides

- [Use the frame and organise photos](docs/using-photoframe.md)
- [Set up LAN access, HTTPS and the Pi service](docs/operations.md)
- [Install or update a signed managed release](docs/managed-updates.md)
- [Troubleshoot the app or its connection](docs/diagnostics.md)
- [Find contributor and maintainer guides](docs/README.md)

## Licence

Photoframe is free software licensed under the
[GNU Affero General Public License v3.0 or later](LICENSE).

Copyright © 2026 mravalanche
