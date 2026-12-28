# Managed release signing setup

## Production trust configuration

Established on 2026-09-20. The Ed25519 public key is
`release/update-signing-key.pem`. Its SHA-256 fingerprint, calculated over DER
SubjectPublicKeyInfo bytes, is:

```text
8066fec68b6ffd9b6dcabbda52ac73c0e0bb0cb74dfbf84e3a4542828e6f30d8
```

The private key is held in the `managed-releases` environment secret
`PHOTOFRAME_RELEASE_SIGNING_KEY`. The environment permits only `v*` tags and requires
approval from `mravalanche`; administrator bypass is disabled. The signing job will
therefore wait for owner approval after a release is published. Review the exact tag,
commit and workflow before approving. Release tags matching `v*` cannot be updated or
deleted under the active repository ruleset, which has no bypass actors.

The initial private-key copy is retained outside Git in the administrator's restricted
local signing directory. Keep an encrypted offline backup before publishing and never
attach the private key to a release or commit it. GitHub cannot return a stored secret.
The first stable managed release is
[v1.4.0](https://github.com/mravalanche/photoframe/releases/tag/v1.4.0).
Its ARM64 bundle passed the build and quality gate, and its signature and archive
digest were independently verified. A Pi Zero 2 W with a 7-inch Inky Impression v1
passed the reported update, scheduled render, restart, and manual rollback soak.
The wider [failure-injection drill](#raspberry-pi-acceptance-drill) remains outstanding;
the repository owner approved the documented exception for this release.

## Establishing or replacing trust

The updater deliberately has no development key or unsigned fallback. Before the
first managed release, the repository owner must:

1. Generate an Ed25519 signing key on a trusted offline/admin machine. Keep the
   private key out of Git and build logs. Export its public key in PEM format.
2. Review and commit only that public key as `release/update-signing-key.pem`.
   Independently compare its fingerprint before installing it on a frame.
3. Create the GitHub environment `managed-releases`, restrict it to protected
   release tags, and store the private PEM as its secret
   `PHOTOFRAME_RELEASE_SIGNING_KEY`. Restrict who can modify this environment.
4. Complete the [Pi acceptance drill](#raspberry-pi-acceptance-drill), then use the
   ordinary develop-to-main and Release Please flow. Published stable releases build
   on ARM64/Python 3.12, run the quality gate, and sign their bundles. The wider
   failure-injection drill was explicitly deferred for v1.4.0; complete it before
   treating those failure cases as physically validated.

The workflow refuses missing keys, mismatched public/private keys, unsupported prereleases,
versions at or below 1.2.1, and replacement of existing assets. A published source
release is not installable by the managed updater until its signed assets exist.
Do not add assets retrospectively to v1.2.0 or v1.2.1.

The signed manifest binds the official repository, exact commit, stable version,
platform, protocol, schema compatibility, bundle name, byte size and SHA-256.
The release archive is deterministic for a given wheelhouse. Dependencies come
from the hash-checked lock export; native wheel compilation can depend on the
builder toolchain, so this is not a claim of bit-for-bit reproducible builds
across arbitrary build hosts. Its install has no package-index network access.

Develop candidates use canonical `X.Y.Z.devN` tags and must be GitHub prereleases
reachable from develop. They use the existing protected signing environment and pinned
key; stable releases must instead be reachable from main. See [managed installation](../docs/managed-updates.md#first-frame-installation) for
first-frame migration.

## Cut a Develop candidate

1. Merge the reviewed change into develop and wait for Tests to pass on the exact commit.
2. Choose an unused version for the next stable version, such as `1.3.0.dev1`.
3. Create an immutable `v1.3.0.dev1` tag at that exact develop commit and publish it as a
   GitHub **prerelease**, with `--latest=false`. Never move or reuse a published tag.
4. The Managed release bundle workflow checks develop ancestry, stamps that version into
   the package, local-project lock entry and build-only release metadata without changing dependencies, runs the quality
   gate on ARM64, builds its offline wheelhouse, and signs the assets. Approve the protected
   `managed-releases` environment for the reviewed tag if prompted.
5. Wait for the archive, `photoframe-manifest.json`, and `SHA256SUMS`. Verify the manifest
   with the independently pinned public key and confirm its exact commit and bundle digest.
   Only then is the candidate installable. A failed candidate gets a new version if code changes.

Example, after replacing COMMIT with the reviewed green develop commit:

```bash
git tag v1.3.0.dev1 COMMIT
git push origin v1.3.0.dev1
gh release create v1.3.0.dev1 --verify-tag --prerelease --latest=false   --title "Develop 1.3.0.dev1" --notes-file candidate-notes.md
```

## Raspberry Pi acceptance drill

Record exact commit, bundle digest, OS, Python version, Pi model and Inky panel.
Use a backed-up test frame, a valid signed candidate and a deliberately unhealthy
signed test candidate from an isolated test signing identity. Never publish test
keys or broken artifacts to the production channel.

1. Migrate a working source installation with configured album, credentials, TLS,
   schedule anchor and next due time. Verify these persist, the displayed image is
   unchanged, the reported version matches the installed wheel, and both services
   survive reboot. Confirm the app cannot write immutable slots or helper files.
2. Check manually and with simulated weekly due time; turn checks off. Disconnect
   networking and confirm the cached authenticated release and clear offline state.
   No check may stage or restart the app.
3. Reject a wrong-key/wrong-repository manifest, corrupted archive, a develop build on the stable channel,
   downgrade, traversal archive and low-disk stage without affecting the app.
4. Start an Inky render, then request an update from two browsers. Verify safe busy
   handling, one operation only, responsive status, and rejection of concurrent writes.
5. Apply a healthy candidate. Confirm version-bound readiness over both HTTP and
   configured HTTPS, reconnect, retained previous slot, unchanged credentials/TLS,
   and the next scheduled photo render at the expected time.
6. Apply the unhealthy candidate. Confirm exactly one automatic rollback, restored
   settings ownership/mode, old version health and clear browser diagnostics.
7. Interrupt helper execution during download, installation, switching and rollback.
   Reboot and verify recoverable state or a clear manual-recovery failure, never a
   restart loop or silent success. Exercise the documented original-install recovery.
8. Soak scheduled refresh/render and reboot behavior on the exact develop revision
   before promoting that revision to main. Record failures and fixes in the PR.

Automated tests simulate these failure boundaries and Linux systemd commands;
they do not replace this physical Pi/Inky acceptance drill.
