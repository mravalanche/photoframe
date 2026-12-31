# Multi-album rotation and offline playback

A frame owner can combine Immich albums, choose how often each contributes,
recover a photo they just missed and leave the Pi rotating through a network
outage. Existing single-album installations must keep working without setup.

This is the implementation brief. Work through the milestones in order, keeping
each change testable. Follow [AGENTS.md](../AGENTS.md) and [PROJECT.md](../PROJECT.md).
Exclude memories, seasonal rules, custom percentages, named presets, new providers,
Wi-Fi provisioning and unrelated platform upgrades.

## 1. Model one active collection

- Trace settings, provider queries, preparation, cache keys, selection, scheduled
  jobs, button actions and render completion before changing the model. Capture
  existing single-album behaviour in tests. Keep provider calls behind the
  provider interface and coordination in services.
- Read legacy album_id and album_name as a selection of one. Migrate atomically
  and idempotently. Preserve credentials, scoped hidden and framing preferences,
  schedule anchor, completed slots, hold, current photo and valid shuffle state.
  Test a real-shaped old configuration twice and document backup and rollback.
- Store ordered unique album IDs with display names as labels. Key assets by
  provider scope and stable asset ID. Retain all memberships but prepare, cache
  and list a shared asset once. Distinct IDs with identical filenames stay distinct.
  Hiding or framing applies across memberships on this frame. Never modify Immich.
- Extend the existing cancellable preparation job. Stage a replacement separately,
  show progress and keep the current collection usable until commit. Reject an
  empty selection. Cancelling, superseding, failing or finding no usable photos
  must leave the old collection intact. Guard against stale jobs publishing late.
  Do not silently commit a subset when a selected album cannot be loaded.

## 2. Make rotation predictable

Keep Album order and Shuffle. Album order uses the existing capture-date and
ID sort over the unique union. Keep Start rotation here. Only show the following
choice for multi-album shuffle. Explain it in one sentence per option.

| Choice | Behaviour |
| --- | --- |
| Equal per photo (default) | Shuffle the unique union. Give each eligible asset one turn before reshuffling a stable collection. |
| Equal per album | Shuffle the non-empty album list in rounds. Give each album one turn per round, drawing from its own shuffled deck. |

With two disjoint albums of 10 and 90 photos, the first mode gives 10 and 90
turns per 100. The second gives 50 and 50. Small albums therefore repeat sooner.
A shared asset can be drawn through either membership in album mode. Charge
only the drawing album for the turn. Apply repeat protection globally by asset ID.

- Separate choosing a candidate from committing a successful display. Polls,
  previews, prefetch and failures consume no turns. Persist enough state to
  resume after restart. Reconcile additions and removals without starting the
  whole deck again. Keep state bounded by collection size and history limit.
- Prefer unseen eligible candidates in the relevant deck. Use recent successful
  displays to avoid repeats across rounds, manual actions and restarts. Defer an
  album within the round if its only choice is the current photo and another
  album can go next. Relax older exclusions first. Never immediately repeat
  when another eligible asset is available, even if a turn must be skipped.
  With one asset, avoid redundant scheduled panel writes. With none, retain
  the panel image and explain why rotation is waiting.
- Preserve schedule timing, timezone, holds, manual navigation and hardware
  controls. Manual Show now and Show again affect recency without consuming
  a scheduled album turn or releasing a hold. Define and test Next, Previous
  and Start rotation here against the same state. Avoid double advancement
  when a button and timer coincide. Do not replay missed updates on reconnect.

## 3. Survive offline restarts

- Persist a versioned local catalogue with membership, minimal rendering metadata
  and cache references. Reuse existing atomic storage where practical. Justify
  any new database with measured needs. Avoid rewriting a large catalogue on
  each turn. Keep files private, exclude credentials and respect location opt-in.
- Load the last committed matching snapshot before waiting on Immich. Recheck
  cache presence and eligibility, skip corrupt or evicted files, and rotate
  available photos on schedule. Never require the entire collection to fit.
  Respect cache_max_bytes and cache_prefetch_count, including during replacement.
  Bound concurrency, decoded image memory and retries. A corrupt snapshot must
  leave the UI available and allow a clean online rebuild.
- Show a quiet readiness summary with usable offline count, last successful
  sync and any actionable failure. Retry in the background using existing
  refresh policy. Distinguish transient failures from confirmed removals or
  revoked access. Never treat a failed fetch as an authoritative empty album.
  Reconcile successful refreshes, retiring assets with no remaining membership.
  Clear invalid local state on provider changes or reset. Prevent stale workers
  and history links from restoring access to removed photos.

## 4. Make photos easy to find and replay

- In Frame settings add searchable multi-selection, persistent selections
  across searches, selected count, confirmation, progress and cancellation.
  Keep the one-album flow short. Show eligible unique counts after preparation.
- In Photos provide a paged, date-grouped gallery with an album filter, an
  unknown-date group and useful empty states. Keep filters and position through
  detail, framing, hide and restore actions. Avoid loading the whole library
  into the browser. Keep existing bulk action scope explicit.
- Add Recently displayed with Show again, reachable from Frame. Keep the latest
  50 successful display events locally across restarts, newest first, with
  thumbnail and frame-local time. Record each successful physical or simulated
  output once, including manual and button actions. Never log previews or failed
  renders as displays. Revalidate on replay, use current framing, and suppress
  hidden or removed photos. Explain unavailable offline items without pinning
  originals. Keep photo history separate from diagnostic logs.
- Follow the shared Jinja components, HTMX update boundaries, focus handling,
  mobile dock and both themes. Keep the runtime independent of Node and external
  assets. Update the demo with overlapping, uneven, empty and long-named albums.

## 5. Evidence required for completion

- Use deterministic clocks and seeded decks. Test the 10/90 example, overlapping
  and identical albums, singleton and empty decks, boundary repeats, changed
  membership, failed writes, concurrent actions and restart midway through a round.
- Run an integration test with a temporary data directory and simulated display.
  Prepare online, show photos, stop the app, disable the provider, restart using
  the same files and advance through several scheduled changes. Evict or damage
  a cached file, restore connectivity with changed membership and verify recovery
  without duplicates, lost preferences or a burst of panel writes.
- Test history limits, replay eligibility, migration, interrupted preparation,
  credential replacement, reset and storage pressure. Measure a large synthetic
  collection with a cache smaller than the source set. Report fixture size,
  peak memory, disk use and restart time with the test environment.
- Exercise selection, gallery and replay in both themes at 320, 390, 768 and
  1280 px. Rebuild checked-in CSS as required. Run `uv run poe check` and
  `npm run test:browser`. Preserve all audit and CI gates. Report any blocked
  checks precisely.
- Update user, operations, testing and roadmap docs. Include a Pi/Inky checklist
  for offline power cycling, buttons, holds, real refreshes and reconnect.
  Distinguish simulated results from physical checks. Commit and push the
  implementation on a feature branch and open a PR against develop with the
  evidence, migration notes and remaining hardware checks. Do not deploy or release.
