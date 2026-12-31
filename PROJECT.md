# Contributing to Photoframe

For installation and everyday use, start with the [README](README.md). See the
[documentation index](docs/README.md) for operator and maintainer guides.

## Architecture

The application is deliberately small and single-process:

- `src/photoframe/__main__.py` resolves the persisted listener and starts Uvicorn.
- `src/photoframe/web/` owns typed HTML-form parsing, FastAPI routes, Jinja/HTMX presentation, and
  endpoint-change restart requests.
- `src/photoframe/services/` owns provider-neutral runtime coordination and validated configuration
  workflows, keeping HTTP handlers away from mutable runtime internals.
- `src/photoframe/models.py` defines validated application, listener, display, refresh, and status
  models.
- `src/photoframe/settings.py` performs locked, validated, atomic TOML writes and manages the
  encrypted provider credential store.
- `src/photoframe/tls.py` creates or validates TLS material without returning private-key content
  to the web layer.
- `src/photoframe/providers/` isolates provider APIs; `immich.py` handles compatible Immich album
  and metadata-search response shapes.
- `services/collection.py` combines memberships and `services/catalog.py` stages a private
  snapshot. A settings transaction publishes its digest. `rotation.py` proposes the next
  scheduled turn. Only a successful output commits it with the display event.
- `selector.py`, `image_processing.py`, `renderer.py`, `display.py`, `lifecycle.py`, and `cache.py`
  separate scheduling, preparation, hardware output, refresh, and local-cache responsibilities.

The browser UI uses FastAPI-rendered Jinja fragments and a vendored HTMX 2.0.4 production build.
The main destinations are Frame, Photos, and Settings, with Software updates inside Settings. Photo actions swap the Photos
region, while background status polls update their own fragments. The interface uses shared Jinja
components, locally built Tailwind and daisyUI styles, and self-hosted fonts. Its two themes and
review screenshots are documented in [the v2 design system](docs/ui-v2-design-system.md). Node is
only needed to rebuild checked-in assets; the running app has no CDN dependency. FastAPI's generated
API page is available at `/docs`. HTML form routes have partial OpenAPI coverage.

See [application data and reset behaviour](docs/operations.md#data-and-reset) for the persisted file layout.

## Development and quality gates

Install the complete locked development environment:

```sh
uv sync --locked --all-groups
```

Use the task for the checks you need.

```sh
uv run poe test          # pytest suite
uv run poe typecheck     # Pyright static type checking
uv run poe check-fast    # deterministic offline commit gate
uv run poe pre-commit    # repository hooks and reviewed secret baseline
uv run poe check         # complete pre-push quality and security gate
```

The complete gate covers tests, Ruff lint and formatting, Pyright static type checking, explicit
unused-name checks, dependency declaration and tree checks, Bandit, tracked-file secret detection, and an installed-dependency
vulnerability audit. The vulnerability audit needs current advisory data. Run `uv run poe --help`
for the individual `deps-*` and `security-*` tasks.

The Tests workflow runs browser integration checks for pull requests to `develop` and `main`.
Run them locally with `npm ci`, `npx playwright install chromium`, and
`npm run test:browser`. They launch the local demo application, open the disclosures
and menus on Frame, Photos, every Settings section and the component showcase, and
check viewport containment at 320, 390, 768 and 1280 pixels. Both themes cover album search, cancellation,
shuffle settings, paging, framing, undo and replay. See the [gallery checks](docs/gallery-testing.md)
for the offline restart test, memory measurement and panel checks. Update controls and release
notes use deterministic local responses. Failure screenshots and traces are retained as CI artifacts. Native select
popups are controlled by the browser/OS; their controls and surrounding layout are
checked after keyboard activation and dismissal.

Tests are organized by subsystem under `tests/`. Network/TLS coverage includes secure defaults,
persisted Uvicorn startup, automatic certificate reuse, incomplete-material refusal, supplied-file
validation/no-overwrite behavior, port errors, confirmation/restart requests, reset behavior, and
the Advanced settings UI contract.

## Branch and release flow

`develop` is the integration branch and the only branch used for device-soak candidates. `main`
contains production-ready revisions only. GitHub Actions runs the same complete gate as local
`uv run poe check`, with each test, lint, formatting, dependency, and security command visible as a
separate step. Changes reach either branch through a reviewed pull request with that check passing.

Use this flow for normal changes and releases:

1. Create a short-lived topic branch from current `develop`, make the change, run
   `uv run poe check`, and open a pull request targeting `develop`.
2. After review and a passing GitHub Actions check, merge to `develop`. For a software release,
   deploy that exact revision to the supported Raspberry Pi and Inky hardware and record the soak result,
   including restarts, scheduled refreshes/renders, and any relevant upgrade or recovery exercise.
3. Fix soak failures through another reviewed pull request to `develop`. Do not patch `main`
   directly or promote a different revision from the one that was soaked.
4. Open a pull request from `develop` to `main` to promote the changes. For a software release,
   complete the planned device soak and the [release checklist](#release-checklist). For a
   documentation-only promotion, verify the full diff is documentation and record the scope in
   the pull request. Require the full check and review before merging.
5. When publishing a software release, review and merge the Release Please pull request, then
   confirm its tag and GitHub release. Confirm the automated `main` → `develop` sync described
   below before branching for the next change.

Release Please automates the final version, changelog, tag, and GitHub release. Commit messages that
reach `main` must follow Conventional Commits: use `fix:` for a patch, `feat:` for a minor release,
and `feat!:`/`fix!:` or a `BREAKING CHANGE:` footer for a major release. Documentation, test, CI,
and maintenance-only changes may use `docs:`, `test:`, `ci:`, or `chore:` and do not trigger a
version bump by themselves. Release Please maintains a protected release pull request against
`main`; merging that reviewed PR creates the `v<version>` tag and GitHub release. Do not hand-edit
its `CHANGELOG.md` or release-version changes. `pyproject.toml` is the authoritative version source;
the Python package version and local entry in `uv.lock` are synchronized in the release PR.

Repository setup requires an Actions secret named `RELEASE_PLEASE_TOKEN`. Use a fine-grained token
for this repository with Contents, Issues, and Pull requests write access so Release Please can
create and label release PRs and their commits can trigger the required **Tests** workflow. The
built-in `GITHUB_TOKEN` is intentionally not used because GitHub suppresses workflow runs caused by
that token, which would leave a release PR unable to satisfy protected `main`.

After any push to `main`, the **Sync main to develop** workflow opens or reuses a pull request from
`main` into `develop`, waits for **Tests**, and enables GitHub auto-merge only when the pull request
is conflict-free. A conflict leaves the pull request open for manual resolution, and a merge into
`develop` cannot retrigger the workflow because it listens only to `main`. The workflow uses the
same `RELEASE_PLEASE_TOKEN`; until that secret is configured, it exits successfully with a clear
skip notice and makes no repository change. GitHub repository auto-merge must remain enabled, but
it does not bypass branch rules, reviews, or required checks.

Repository rules should block direct pushes to `main`, require a pull request and approving review,
and require the **Tests** status before merge. Apply the
same pull-request and status-check gate to `develop` so integration history always represents a
candidate that passed the repository check.

## Release checklist

Before tagging or pushing a release candidate:

- [ ] Confirm the version and user-visible scope.
- [ ] Run `uv lock --check` and `uv run poe check` with current advisory data.
- [ ] Review the complete diff, including generated lock or secret-baseline changes.
- [ ] Confirm [quick-start commands](README.md#install-and-run), local Markdown links and heading anchors.
- [ ] Pass `npm run test:browser`, including open disclosures, menus and conditional controls
  at phone, tablet and desktop widths; review any failure screenshots or traces.
- [ ] Test a clean first run at HTTP `127.0.0.1:8000`.
- [ ] Test confirmed changes for LAN binding, port, automatic HTTPS, and supplied HTTPS files.
- [ ] Verify systemd install, restart, boot startup, logs, and uninstall on Raspberry Pi.
- [ ] Confirm no credentials, private keys, data-directory files, caches, or test artifacts are
  tracked.
- [ ] Record known limitations, migration notes, and recovery steps in the release notes.
- [ ] Commit reviewed changes and use the protected develop-to-main and Release Please PR flow.
  Let Release Please create the stable tag; follow the [signing guide](release/README.md) to approve the build and verify its assets.

## Roadmap

See [open product and reliability work](docs/roadmap.md).
