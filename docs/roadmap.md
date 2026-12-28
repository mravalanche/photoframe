# Roadmap

This is the maintainer backlog. See the [release notes](../CHANGELOG.md)
for shipped features and the [user guide](using-photoframe.md) for how to use them.

## Product priorities

- [ ] **Recently displayed.** Keep a bounded history of successfully displayed photos with
  **Show again**. Do not record previews or failed renders as displayed photos.
- [ ] **Memories from past years.** Offer photos from around this date in previous years,
  restricted to explicitly selected albums. Show the year clearly, respect hidden photos,
  avoid excessive repetition, and fall back to ordinary rotation when nothing matches.
- [ ] **Mix several albums.** Combine selected albums into one rotation with duplicate removal
  and predictable ordering. Respect resource limits; named presets can follow the basic mix.
- [ ] **Find photos faster.** Add searchable albums and a paged, date-grouped photo chooser
  instead of relying only on a long thumbnail rail. Revisit priority if library size makes
  discovery a frequent problem.

## Developer maintenance and appliance reliability

- [ ] **Read-only network diagnostics.** Consider interface state, local address, cached Wi-Fi
  signal and locally retained state transitions. Investigate actual NetworkManager behavior on
  the Pi before choosing any separately authorised reconnect or watchdog changes.
- [ ] **Review outdated code, dependencies and tooling.** Audit runtime/development dependencies,
  Python APIs, GitHub Actions, installer assumptions and documentation. Record supported versions
  and replace obsolete usage with tested alternatives; distinguish useful upgrades from churn.
- [ ] **Evaluate Python 3.14.** Check application and dependency support, especially Pillow,
  Inky/GPIO integrations and ARM64 wheels, then test on the physical Pi before deciding whether
  to raise the supported/minimum Python version. The current managed bundle/helper contract is
  Python 3.12: plan interpreter provisioning, bundle compatibility, migration and rollback before
  changing it. Keep project metadata, lockfile, CI, tooling and installation docs consistent.
- [ ] **Eliminate deprecation warnings.** Audit startup, normal browser workflows, tests and
  release builds. Address the observed FastAPI `on_event` lifecycle and Starlette/httpx test-client
  deprecations, plus any others found, through supported APIs/dependencies rather than blanket
  suppression. Add a focused warning-as-error regression gate once the baseline is clean.
- [ ] **Reliable offline rotation, including after reboot.** Existing originals are cached, but
  the catalog is held in memory. Persist enough catalog/prepared-photo state to keep rotating
  available photos through an offline restart. Provide concise readiness/failure information
  without requiring users to manage a cache queue; preserve storage and memory bounds.

## First-time setup — deferred planning, 2026-11-05

The [headless installer](operations.md#headless-first-boot) configures the app listener
and HTTPS. Wi-Fi provisioning is deferred.

- [ ] **Choose a headless onboarding route.** Compare these options before implementation:
  - **Pre-provision with Raspberry Pi Imager:** configure home Wi-Fi while preparing the SD card,
    then guide the owner to the frame's local address and app setup. Lowest added complexity;
    retain it as a fallback, although changing networks may require another setup route.
  - **Temporary Pi setup hotspot plus QR code (preferred direction to prototype):** show a
    per-device, protected hotspot's join QR on the Inky panel, with its name, manual join details
    and setup address. The phone joins the Pi, then a local setup page accepts the home network
    and password. A Wi-Fi join QR connects the scanning phone to the encoded network; it does
    not by itself transfer the home's Wi-Fi credentials to the Pi. Use a separate link/QR for
    the setup page if needed. Test hotspot support and the hotspot-to-home-network handover on
    the supported Pi/OS before committing to this route; do not assume concurrent connections.
  - **Companion-assisted provisioning:** investigate Bluetooth or a companion application if
    hotspot handover proves unreliable. This may avoid switching the phone's Wi-Fi, but adds
    client-platform, pairing and maintenance work; defer unless the simpler routes fall short.
- [ ] **Define a complete first-run journey.** Sequence network connection, local-address
  discovery, provider setup, album choice and the first successful render. Separate successful
  Wi-Fi association from provider/internet availability. Keep the flow usable offline, with
  manual alternatives to QR scanning and clear progress on the frame and phone.
- [ ] **Design the provisioning security and recovery boundary before building it.** Keep the
  normal web app unprivileged; separately review a narrow OS networking helper and installer
  permissions. Authorize setup through physical presence or a device-specific setup secret;
  choose how the local page protects submitted credentials. Keep home passwords out of QR
  codes, URLs, app settings, diagnostics and downloads; let the OS network manager retain them.
  Make setup access time-limited, shut it down after success, and remove the displayed join
  secret from e-ink. Specify an explicit physical recovery action rather than opening setup
  automatically after every transient outage. Preserve existing app settings and saved working
  network profiles until a replacement is confirmed.
- [ ] **Prove the future prototype on hardware.** Cover fresh boot without internet, supported
  phone QR scanning and manual entry, incorrect passwords, hidden SSIDs and supported bands,
  interruption/reboot during handover, reconnecting the phone to the home network, finding the
  new frame address, and deliberate setup re-entry after a router change. Confirm that ordinary
  operation does not expose setup endpoints or retain credential-bearing logs/display content.

Reference capabilities: [Raspberry Pi Imager OS customisation](https://www.raspberrypi.com/documentation/computers/getting-started.html)
and [NetworkManager hotspot commands](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html).
These establish available building blocks, not a validated Photoframe provisioning design.

## P0 — security, recovery, and release confidence

- [ ] Define and implement an optional authentication model before recommending access beyond a
  single trusted household.
- [ ] Add an explicit automatic-certificate inspect/rotate/recover workflow that never exposes the
  private key.
- [ ] Add settings schema migrations, backup/restore guidance, and recovery tests for interrupted
  upgrades.
- [ ] Exercise a release candidate on supported Raspberry Pi and Inky combinations, including
  HTTP-to-HTTPS endpoint restarts and boot recovery.

## P1 — usability, accessibility, and API clarity

- [ ] Consider extending [displayed-photo details](using-photoframe.md#view-photo-details-and-location)
  to selected previews. The original [design notes](photo-metadata-plan.md) also record the
  proposed physical-panel caption.
- [ ] Complete typed OpenAPI request bodies and response models for form routes and `/health`.
- [ ] Run a dedicated WCAG and assistive-technology audit covering focus, contrast, reduced motion,
  and HTMX status announcements.
- [ ] Add UI guidance for discovering the frame's current LAN address without implying that
  `localhost` works remotely.

## P2 — compatibility and visual coverage

- [ ] Add a small set of annotated setup/UI screenshots and, once the user supplies it, use a real
  photo of the finished physical frame as the project hero/intro image.
- [ ] Broaden visual regression coverage across mobile browsers and intermediate viewport widths.
- [ ] Track Immich API compatibility across supported server releases with fixture-based contract
  tests.
- [ ] Evaluate additional photo providers behind the existing provider interface.
- [ ] Add optional metrics export without weakening the local-first default.
