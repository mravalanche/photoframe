# Install and operate Photoframe

For an interactive source install, use the [README quick start](../README.md#install-and-run).
This guide covers the Raspberry Pi source service, browser access and local data.
For signed, web-managed installations, see [Managed updates](managed-updates.md).

## Raspberry Pi and systemd

Use a Raspberry Pi with Raspberry Pi OS, access to the package repositories, and a
supported Pimoroni Inky display. Clone the repository as the account that will
run Photoframe. To install a specific stable version, check out its tag from the
[release list](https://github.com/mravalanche/photoframe/releases) before running
the installer.

The source installer manages the systemd service for a checkout. If the
`photoframe-updater` service already manages your frame, follow
[managed updates](managed-updates.md) to avoid replacing the managed app unit.

```sh
git clone https://github.com/mravalanche/photoframe.git
cd photoframe
```

For a Pi with a browser, install and check the service:

```bash
sudo bash ./scripts/install.sh
sudo systemctl status photoframe
```

On a fresh install, open <http://127.0.0.1:8000> on the Pi. For access
from another device, follow [headless first boot](#headless-first-boot).

The installer is safe to run again after an update. It:

1. refuses to run the application as root;
2. installs UFW and, when needed, `uv` using the official HTTPS installer;
3. creates an owner-only data directory and locked virtual environment, then runs
   `uv sync --frozen --extra inky` as the service account;
4. renders the hardened `systemd/photoframe.service.template` with absolute paths;
5. enables the service at boot; and
6. starts or restarts it unless `--no-start` is supplied.

The service account defaults to the non-root user who invoked `sudo` (`$SUDO_USER`). This preserves
the existing checkout ownership and avoids a privileged daemon. `--user USER` selects another
existing non-root account; that account must be able to traverse and read the checkout. The data
directory is assigned to that user and mode `0700`; runtime-created settings, secrets, cache, and
TLS keys inherit the unit's `UMask=0077`. If root invokes the script directly, `--user` is required.

Useful commands and variants:

```bash
sudo bash ./scripts/install.sh --user pi --data-dir /var/lib/photoframe
sudo bash ./scripts/install.sh --uv-bin /opt/uv/uv
sudo bash ./scripts/install.sh --no-start
sudo systemctl status photoframe
sudo journalctl -u photoframe -f
sudo bash ./scripts/uninstall.sh
```

Use `--no-install-uv` to require a preinstalled `uv`. Otherwise the installer first searches as the
service user and installs only when no executable is found. A supplied `--uv-bin` must be an
absolute executable path and must successfully run as the service user. Downloads require valid
HTTPS, CA roots, DNS, and any site proxy configuration; failures stop with a focused error rather
than leaving a partially configured service. The uninstaller removes only the systemd unit; it
preserves the checkout, UFW policy, dependencies, and data.

The service launches the `photoframe` console entrypoint, so it honours the listener saved in
`settings.toml`; it is not permanently fixed to localhost. The unit uses `NoNewPrivileges`, a
private temporary directory, read-only system paths, and an explicit writable data directory.
Generated TLS files therefore work without granting write access to the rest of the system.

### Headless first boot

Connect the Pi to your network first, for example with Raspberry Pi Imager
network settings or Ethernet. The headless installer configures the web
listener. Use it only on a trusted network where everyone who can reach the app
may change its settings. Read the [security model](#security-model-and-limitations)
before enabling LAN access.

From the checkout, install with the headless listener and stage firewall rules:

```bash
sudo bash ./scripts/install.sh --headless
```

`--headless` changes only the persisted `[network]` settings, preserving provider, album, display,
and schedule settings on a reinstall. It selects `local_network` (`0.0.0.0`), port `8123`, HTTPS,
and an automatic certificate. The certificate is generated before systemd starts and is reused on
later installs. Without `--headless`, existing listener settings are preserved and a fresh install
continues to default to HTTP `127.0.0.1:8000`.

The installer always installs UFW. Review the existing firewall and SSH policy
before enabling it over a remote connection. Use the actual SSH port if it
differs from 22.

```bash
sudo bash ./scripts/install.sh --headless                         # stage rules; do not activate UFW
sudo bash ./scripts/install.sh --headless --enable-ufw            # allow SSH/22, then activate UFW
sudo bash ./scripts/install.sh --headless --enable-ufw --ssh-port 2222
sudo bash ./scripts/install.sh --headless --firewall-source 192.168.10.0/24
sudo bash ./scripts/install.sh --headless --firewall-source none  # manage access outside this script
```

The default firewall source, `local`, creates one rule per directly connected non-loopback IPv4
subnet. Use an explicit trusted IPv4 or IPv6 CIDR when route discovery is ambiguous. `any` is
accepted only as an explicit choice and exposes the port on every interface allowed by upstream
networking; Photoframe has no login, so this is rarely appropriate. `none` skips the application
rule. If UFW is inactive, the installer stages rules but does not activate it unless
`--enable-ufw` is present. Before activation it permits the selected SSH TCP port, preventing the
usual remote lockout. This does not account for a more complex SSH source restriction; configure
such policy yourself and omit `--enable-ufw` when necessary.

Find the Pi's local address with `hostname -I`, then browse from another device to
`https://<pi-address>:8123`. Review startup with `sudo systemctl status photoframe` and
`sudo journalctl -u photoframe -b` if it is not reachable. A host firewall must also allow the
chosen port from the local network. `sudo ufw status verbose` shows the effective host policy.

Binding to `0.0.0.0` makes the service reachable through the Pi's network interfaces; it does not
by itself publish the service to the internet. Do not add router port forwarding or a public
firewall rule. Photoframe has no application authentication, so anyone who can reach it can change
its settings. Automatic HTTPS encrypts traffic but its local certificate is not automatically
trusted by browsers; expect to accept it or install an appropriate trust configuration on each
client. After connecting, follow the [first-photo walkthrough](../README.md#show-your-first-photo).
You can make later listener changes in **Settings → Advanced & recovery**.

## Network and HTTPS

Network settings live in **Settings → Advanced & recovery** and persist under `[network]`
in `settings.toml`.

| UI choice | Bind address | Intended reach |
| --- | --- | --- |
| This device only | `127.0.0.1` | Processes and browsers on the frame itself |
| Devices on my local network | `0.0.0.0` | Interfaces allowed by the host firewall, intended for the local network |

New installations use `127.0.0.1`, port `8000`, and HTTP. Port values are validated from `1` to
`65535`. `0.0.0.0` is a wildcard bind, not an address to enter in a browser: another device should
use the frame's LAN IP or a locally resolvable hostname. Binding to `0.0.0.0` does not itself create
public-internet exposure, but firewall rules, router port forwarding, or other external network
machinery can make it reachable beyond the LAN.

HTTP and HTTPS are both first-class server modes. No reverse proxy is required; any VPN, gateway,
firewall, public certificate automation, or other external network machinery can remain on another
system.

### Automatic local certificate

When **Automatic local certificate** is selected, Photoframe creates a self-signed certificate and
unencrypted private key under `PHOTOFRAME_DATA_DIR/tls/` if neither file exists. The TLS
directory and files are made owner-only where the platform supports it. Creation uses exclusive file semantics, so existing
or incomplete material is not silently overwritten. On later starts the same pair is validated and
reused.

The certificate includes local names and addresses known when it is generated. It encrypts traffic,
but browsers and client devices do not trust it automatically. Expect a certificate warning until
the certificate is explicitly accepted or an appropriate trust configuration is installed. A LAN
address acquired after generation can also require regenerating the automatic pair or using a
certificate whose names cover the chosen address.

Do not copy the private key into settings, browser fields, tickets, or logs. Photoframe never renders
the generated key or its path into the UI.

### Supplied certificate and key

**Use supplied files** accepts explicit filesystem paths. The certificate and key must:

- exist as readable regular files for the service account;
- be PEM encoded;
- form a matching server certificate/key pair;
- use an unencrypted private key so unattended startup cannot prompt for a password; and
- contain a certificate that is currently valid.

Photoframe validates the pair before saving the listener configuration and does not modify or
replace supplied files. With the systemd hardening in this repository, place files somewhere the
service account can read; only the Photoframe data directory is writable by the service.

### Restart and reconnect

Saving any listener, port, protocol, or certificate change requires an explicit confirmation. The
response shows the next address, then the supported console entrypoint stops and recreates Uvicorn
in the same process with the saved configuration. The browser can remain on a now-inactive URL, so
reconnect using the previewed scheme, host, and port after the listener is ready.

Startup validates the saved configuration and prepares automatic TLS before binding. Invalid or
incomplete TLS material stops startup rather than falling back silently to HTTP. Correct the files
or edit `settings.toml` offline, then restart the process or service.

## Security model and limitations

Photoframe is intended for a device and local network, not direct public hosting.

- There is no application login, account system, authorization layer, or multi-user isolation.
- HTTPS provides transport encryption only; it does not authenticate a user to Photoframe.
- A client that can reach the UI can change provider, display, listener, and reset settings.
- Do not expose the configured port through public router forwarding or a public firewall rule.
- If remote access is required, enforce authentication and access policy in separately managed
  network infrastructure, such as a private VPN or authenticated gateway.
- The Immich API key should have only the album and asset read permissions Photoframe needs.
- The API key is encrypted at rest, but its Fernet key is stored on the same machine. This protects
  against casual disclosure, not compromise of the application account or host.
- Supplied private-key paths are persisted because Uvicorn needs them at startup. Their contents
  are never stored in `settings.toml`, rendered to the browser, or intentionally logged.
- Treat the application account and owner-protected data directory as the local security boundary.

## Display and image pipeline

Install Inky support with `uv sync --extra inky`; the Pi installer includes this extra. At startup,
Photoframe asks Inky to identify the panel and persists its model and native dimensions. If probing
is unavailable, choose **Pimoroni Inky** and enter both native dimensions manually. Choose **Simulated display**
for hardware-free use, with both native dimensions entered manually.

Each render uses the cached or downloaded original when possible, applies EXIF
orientation, converts to RGB, and resizes to the panel dimensions. **Fill frame**
uses a centred crop. **Show whole photo** fits the image over the selected
background. The display driver handles the panel palette.

Immich responses are capped at 32 MiB. The collection accepts up to 20,000
unique photos and 100,000 album memberships. A photo in three albums counts
once towards the first limit and three times towards the second. If preparation
exceeds either limit, select fewer albums. Photoframe
downsamples large JPEGs before decoding, and uses the provider preview when
available for images it cannot decode at full size, including unsupported HEIC
originals. Images the renderer cannot prepare are excluded. Gallery thumbnails
request the smaller Immich thumbnail rendition.

### Display buttons

Under **Settings → Display hardware → Display buttons**, assign each physical letter to
**Next photo** (A by default), **Previous photo** (B), **Random photo** (C) or **Off** (D).
Save button actions to apply them immediately. Assignments live in `[device.buttons]` in
`settings.toml`. You can prepare them before connecting the panel.

Next and previous wrap around in the combined album or shuffle order. Random skips the current
photo and leaves the shuffle order intact. Like the web Next photo control, navigation requires
at least two eligible photos, clears a pending preview and leaves the automatic schedule unchanged.
Wait for the frame to be idle. Holding a button does not repeat, and presses during a refresh,
album change or maintenance are discarded.

Photoframe uses the detected Raspberry Pi driver and Pimoroni’s wiring for
[seven-colour](https://github.com/pimoroni/inky/blob/v2.4.0/examples/7color/buttons.py)
and [Spectra 6](https://github.com/pimoroni/inky/blob/v2.4.0/examples/spectra6/buttons.py)
Impressions. UC8159, AC073TC1A, E640 and E673 use BCM GPIO 5, 6, 16 and 24 for A–D.
EL133UF1 (13.3-inch) uses 25 for C. Other drivers, including pHAT and wHAT, manual
fallback profiles, demo and simulated displays do not claim button lines.

If the card reports unavailable buttons, check the service account’s GPIO access and whether
another program owns those pins. Save hardware settings to retry detection. Display rendering
continues independently. During device soak, check each physical letter, a held press, a press
while busy and a remapped action after restart. Confirm the next automatic change stays scheduled.

## Monitoring, refresh and cache

The unattended worker refreshes the selected albums. The frame checks new
photos one at a time, prefetches eligible images and evicts the least recently
used images from `photo-cache/` as space runs out. Adjust these limits in
`[refresh]` with the service stopped.

| Setting | Default | Purpose |
| --- | --- | --- |
| `cache_max_bytes` | 4 GiB | Limit the size of cached originals |
| `cache_prefetch_count` | 30 | Limit how many eligible photos each prefetch considers |
| `catalog_refresh_seconds` | 3,600 | Refresh the selected catalog each hour |
| `retry_seconds` | 300 | Retry a failed refresh after five minutes |
| `health_stale_seconds` | 7,200 | Report stale health two hours after the last success |

The prefetch count limits how many images the frame tries to keep ready. Initial
preparation can download more to check that they decode. A replacement can use
free cache space while it loads. It can displace the previous collection only
after the settings change succeeds. Allow extra space for metadata, thumbnails
and temporary files used during atomic writes.

At startup, the frame loads the last matching catalogue before contacting
Immich. It checks cached files for damage and skips missing or unusable photos.
A damaged catalogue leaves the UI accessible. Reconnect and refresh to rebuild
it. A timeout keeps the last good collection and schedules a retry. A successful
refresh removes photos that have lost their last membership. If Immich denies
account access or confirms a selected album is unavailable during refresh,
the frame clears local photo data. Check the key, refresh the album list and
confirm the albums you can still access.

Refresh status records attempts, successes, failures, cache size, scheduled
completion and render errors. Display history is separate from diagnostics.

`GET /health` and `HEAD /health` report whether the photo-refresh and frame-render lifecycle is healthy:

- HTTP 200 with `status: healthy` follows a successful, non-stale refresh.
- HTTP 503 with `status: degraded` is returned before the first success, after a failed refresh,
  when the most recent success exceeds `health_stale_seconds`, or after a display render failure.

The JSON response includes retry timing, cache usage, and failure context, allowing monitoring to
detect a running process that can no longer refresh its source or physical display. A reachable web
page can therefore coexist with a degraded health response. The response is not cached.

Recent app events and failures are available under **Settings → Advanced & recovery →
Activity & diagnostics**, with a downloadable history. For log limitations and read-only Pi
network checks, see [diagnostics and connectivity](diagnostics.md).

Use `GET /health/live` or `HEAD /health/live` when a monitor should check only that the web process
is responding. This returns HTTP 200 independently of provider and display health. `/health/update`
remains the version/readiness endpoint used by the managed update helper.

## Data and reset

Application state defaults to `./data`. Set `PHOTOFRAME_DATA_DIR` before starting the process or
service to choose another location. The Pi installer passes its selected data directory explicitly and puts its Python
environment under `venv/` there.

The data directory holds the following files.

- `settings.toml` stores settings, the schedule, refresh status, shuffle
  progress and the latest 50 display events.
- `.secret-key` and `secrets.bin` hold the local Fernet key and encrypted Immich API key.
- `photo-cache/` holds originals or fallback previews and integrity information.
- `catalog-<digest>.json` holds versioned memberships and rendering details.
  It excludes credentials, place names and coordinates. Location can still
  exist in original files and the private settings for the displayed photo.
- `displayed-photo.png` holds the panel preview and `display-history/` holds
  small thumbnails for up to 50 successful displays.
- `diagnostics.json` retains a bounded log of app events across restarts.
- `tls/photoframe-local.crt` and `tls/photoframe-local.key` hold the automatic
  HTTPS certificate and private key when used.

Settings and secrets are written atomically and made owner-readable/writable where supported.
The installer additionally creates the data directory with mode `0700`. Hand edits to
`settings.toml` are validated on the next load; restart Photoframe after an offline edit.

**Settings → Advanced & recovery → Reset Photoframe** restores application and listener settings to defaults, removes the stored provider
credential, cached photos, catalogue, panel preview and display history, and clears runtime selection. If the listener changes, the
server returns to HTTP on `127.0.0.1:8000` and restarts. An existing app-generated TLS identity is
retained under `tls/` and can be reused if automatic HTTPS is enabled again. Operational
diagnostics history is also retained; see [diagnostics and connectivity](diagnostics.md)
for its contents, retention limits and troubleshooting steps.

## Back up, upgrade and roll back

Before the first start on this version, stop Photoframe. For a systemd
installation use `sudo systemctl stop photoframe`. Take a private backup of
the **whole data directory**, including hidden files, with ownership and
permissions preserved. Keep the matching application version and any supplied
TLS files. The backup contains photos, the encrypted API key and the key to
decrypt it. Protect it like the frame itself.

The first load replaces the legacy `album_id` and `album_name` with one entry
in `frame.albums` and saves schema version 3 atomically. Reopening the file
leaves the migration in place. Credentials, hidden and framing choices,
schedule anchor, completed slots, pause, current photo and valid shuffle
progress carry over. Allow one successful online refresh to build the local
catalogue before relying on an offline restart.

To roll back, stop the app again and set aside the upgraded data. Restore the
matching earlier application and **complete** pre-upgrade backup together.
Check ownership and access before restarting. Avoid running an older version
against upgraded settings or combining keys and data from different backups.
Changes since the backup will be absent from the restored frame.
