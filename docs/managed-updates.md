# Managed web updates

The **Settings → Software updates** page shows the actual installed distribution version. Source
checkouts can discover stable releases but cannot overwrite themselves. Managed
installations can download and verify a release, then apply it with an explicit
**Apply & restart** confirmation. Checks run weekly with jitter and can be disabled;
they never download or install automatically.

## Requirements

Use the [official releases page](https://github.com/mravalanche/photoframe/releases)
to find a release with both its ARM64 archive and signed manifest. Stable managed
archives start at v1.4.0. Check the [signing guide](../release/README.md) for the
pinned public key fingerprint.

The supported managed target is **Linux ARM64, glibc 2.36 or newer, CPython 3.12**
(64-bit Raspberry Pi OS Bookworm or compatible). Install a root-owned Python 3.12
with its `venv`/`ensurepip` support first; the system Python on your Pi may be a
different version. A user-writable uv interpreter is unsuitable for the root
helper. The bundle contains the locked Inky extra and native wheels built on ARM64
Bookworm; installation uses its offline wheelhouse. Other CPU architectures,
Python minor versions and operating systems are not managed targets yet.

## One-time migration

Keep the existing checkout and its original virtual environment until the managed
installation has passed acceptance. Back up the existing data directory, including
hidden files, and record its path, service account, listener address and unit.
Do not publish that backup: it contains the encrypted provider credential and key.

Obtain the chosen signed candidate or stable release archive and `photoframe-manifest.json` from
the official release. Obtain the reviewed `release/update-signing-key.pem` through
an independently trusted checkout and compare its fingerprint. A key downloaded
beside a bundle is not an independent trust anchor.

Run the bootstrap from a reviewed checkout with its dependencies installed.
Replace the paths and `pi` below. The first Python path runs the bootstrap.
For a checkout installed by `scripts/install.sh`, it is typically
`DATA_DIR/venv/bin/python`. The separate `--python` path must point to
the root-owned CPython 3.12 interpreter for the managed app and helper.

```bash
sudo /path/to/source-environment/bin/python -m photoframe.updater.bootstrap \
  --user pi --data-dir /path/to/existing/data \
  --python /usr/bin/python3.12 \
  --bundle /path/to/photoframe-VERSION-linux-aarch64.tar.gz \
  --manifest /path/to/photoframe-manifest.json \
  --public-key /path/to/reviewed/update-signing-key.pem
```

No update PIN or passphrase is required during installation or browser updates.
Existing photos, settings, credentials, TLS identity,
album selection and scheduling remain in their original data directory. The
bootstrap replaces the systemd unit, keeping a recovery copy of the original.
Saved listener and firewall settings are preserved.

Managed layout:

| Path | Purpose |
| --- | --- |
| `/opt/photoframe/versions/VERSION` | Root-owned release and its own installed environment |
| `/opt/photoframe/current` | Atomic pointer to the active release |
| `/opt/photoframe/helper-venv` | Independent root-owned updater runtime |
| `/opt/photoframe/snapshots` | Private pre-update settings snapshots |
| `/etc/photoframe` | Pinned public key and helper token |
| `/var/lib/photoframe-updater` | Root-owned durable job and rollback state |
| Existing data directory | App-owned persistent photos, settings, secrets and TLS |

The helper protocol is intentionally versioned. A future incompatible helper
protocol or signing-key rotation requires an explicit administrator migration;
ordinary app updates cannot silently replace the trust anchor or privileged helper.

## Routine use and failure handling

Open **Settings → Software updates** and choose **Check now**. Review the release notes,
choose **Download & verify**, then **Apply & restart**. Applying waits for application work and the physical display to become
idle; a busy frame leaves the current version running. Other writes are temporarily
rejected while activation is underway.

The helper verifies the pinned signature, repository, version, platform, compatibility,
download size and digest before installing. It rejects releases outside the selected channel, downgrades,
arbitrary paths, unexpected archive contents and insufficient disk space. Installation
and switching are serialized. Repeated requests cannot create concurrent updates.

The page polls job progress and reconnects after restart with bounded backoff. The
helper checks application readiness and the expected version independently of
Immich availability, using the saved HTTP/HTTPS listener. A failed activation
restores the previous release and pre-update settings once. Failed or interrupted
rollback stops automatic attempts and reports manual recovery. A successful update
retains one previous release; **Restore previous version** also restores that
release's settings snapshot, so configuration changes since the update are lost.

If the page cannot reconnect, use SSH:

```bash
sudo systemctl status photoframe photoframe-updater
sudo journalctl -u photoframe -u photoframe-updater --since '30 minutes ago'
sudo cat /var/lib/photoframe-updater/state.json
readlink -f /opt/photoframe/current
```

Do not delete slots, snapshots or state while an operation is active. Record the
job's failure and selected version before repair. For failed initial migration,
restore the preserved original service unit and start its unchanged checkout only
after the managed service/helper are stopped and the saved settings are restored.
Do not run both installation types against the same data directory.

## Security boundaries

The web process remains unprivileged and cannot write release slots or the helper
runtime. The helper accepts only fixed versioned operations over a restricted local
socket and token; release URLs and repository are fixed. The browser uses a short
session established automatically, with HttpOnly/SameSite cookies, CSRF and Origin
checks. These checks protect browser requests; they do not authenticate users.
Anyone who can access the app can request an official signed update or rollback.
Use the app on a trusted network and use HTTPS for the LAN listener.
Existing installations with an old `update-pin.hash` file can leave it in place;
the app no longer reads it and no credential migration is necessary.

Signing authority and a compromised root account remain trusted. The helper's
local token is available to the app account, so a compromised app process can
request official signed operations but cannot supply arbitrary privileged code.
Root-owned paths and their ancestors must never be writable by the app account.

## Signed develop channel

Stable is the default. Managed frames can explicitly choose **Develop — testing builds**
on Software updates, then **Check now**, **Download & verify**, and **Apply & restart**.
Changing the channel does not download, restart, or downgrade the frame. Weekly checks
use the chosen channel. Both channels use the same independently pinned production key;
the signed version identifies the channel. Only canonical `X.Y.Z.devN` versions belong
to Develop. Stable excludes them even when their signatures are valid.

Develop builds are immutable GitHub prereleases from reviewed commits reachable from
`develop`. They are not marked Latest. Discovery selects the greatest valid develop
version among the latest 100 releases with a manifest asset, verifies the signature,
and checks the manifest matches that exact tag. In-progress builds without manifests
are skipped. Cached checks never cross channels. Other prerelease formats are rejected.

Version ordering is `1.2.1 < 1.3.0.dev1 < 1.3.0.dev2 < 1.3.0`. To leave Develop,
select Stable and install its release when it is newer. Choosing Stable does not install
an older version; use Restore previous version only when that retained slot is suitable.

### First frame installation

The first develop candidate still needs the one-time migration above. Use a reviewed
checkout of the channel-capable bootstrap and add **`--channel develop`** to that command.
Without this explicit flag, bootstrap rejects develop bundles. Use the existing source
installation's actual interpreter (often `DATA_DIR/venv/bin/python`), not an assumed `.venv`.
The `--python` interpreter for the managed installation must still be root-owned CPython 3.12.
After migration, select Develop on Software updates to opt into subsequent candidates.
Keep the source checkout, original environment and private data backup until acceptance passes.

The independent helper must include this channel support; merely replacing an old web app
cannot upgrade a privileged helper. No managed release predates the introduction of this
channel. Any manually provisioned earlier helper needs an explicit administrator migration.

Testing a candidate for promotion includes the
[device acceptance drill](../release/README.md#raspberry-pi-acceptance-drill).

### Advanced release selection

Software updates includes **Advanced: choose a release**. Load the published versions for the
selected channel, choose a version newer than the running app, and choose **Verify selected
release**. Publication dates and asset availability in the list are discovery metadata, not
proof of trust or compatibility. Verification authenticates that one tag's manifest with the
independently pinned public key and checks its exact version, channel, platform, updater protocol,
settings compatibility and ability to restore the retained settings schema. A release with no
complete signed bundle, a bad signature, incompatible settings, or an equal/older version cannot
be installed through this picker.

**Download & verify selected** then fetches and authenticates that exact published release again
inside the privileged helper. It does not accept browser-provided URLs or manifests and does not
depend on a prior browser verification result. **Apply & restart** still requires the normal
confirmation and applies only the helper's staged version. Regular **Check now**, weekly checks,
and the main download action continue selecting the latest release as before.

Discovery is bounded to the latest 100 official GitHub release records, at most 2 MiB of metadata,
and 12 versions shown. It never downloads every listed manifest. Signatures and compatibility are
checked only for the selected version, with bounded requests to fixed official tag URLs.

This feature requires a privileged helper advertising `selected_releases_v1`. Older helpers retain
their latest-release-only policy; the picker explains that an administrator must update the helper
before exact-version installation is enabled. Installing a new web app does **not** update the
independent root-owned helper. An administrator must explicitly review and provision the helper
upgrade using the managed installation procedure, preserving the existing public key, protected
paths, service identity and recovery backup. The web app never replaces the helper or changes its
trust configuration. A disconnected helper is shown as unavailable rather than mistaken for an
old helper. Source installations can inspect the bounded release list but cannot install releases.
