# Standalone demo and gallery checks

Use the local demo to review the Photos mosaic, framing and hidden-photo recovery.
The demo keeps its settings separate from a live frame.

## Start the standalone demo

From the project checkout:

```sh
uv sync --locked --no-dev
uv run --no-sync python scripts/run_standalone.py
```

Open <http://127.0.0.1:8765/photos> on the machine running the app. The launcher binds only
to loopback and uses the built-in local demo provider and display simulator. It needs no
Immich connection, API key or physical display. Node is needed to rebuild CSS and run
browser checks, but not to run the app.

The demo keeps the display simulator even when hardware settings are saved. The launcher
also disables inherited managed-installation markers, so it cannot activate the system updater.

Demo state is retained in the ignored `.standalone-data/` directory in this checkout.
Restarting with the same directory preserves saved photo layouts, hidden choices and
diagnostic history. Production data is separate. The launcher refuses to reuse a
non-empty directory without its standalone marker.

Use `--port 8766` if the default port is occupied. For a fresh session, choose a new empty
directory with `--data-dir /tmp/photoframe-gallery-review`. Stop the foreground app with
Ctrl+C.

## Interactive walkthrough

1. Open Photos at desktop and phone widths. Confirm portraits and landscapes retain their
   proportions as the mosaic reflows. Check the framing key and corner icons in both themes.
   Open a thumbnail and check the full accessible filename, keyboard focus and touch targets. Confirm the sole corner X stays visible while scrolling, and backdrop clicks dismiss the editor.
2. Try Fill frame and Whole photo with Soft photo, Colour wash, White and Black.
   Save framing, close and reopen the modal. Confirm the preview, saved background and
   green Fill or amber Whole marker agree. Use Show now with the
   simulator and check the distinct On frame now badge.
3. Hide a photo, use Undo, then hide and restore it from hidden-photo recovery. Check
   default and bulk layouts, and open all disclosures and menus without horizontal page
   scrolling.
4. On Frame, confirm a preview explanation disappears after four seconds, leaving only a quiet marker outside the photo; polling must not bring it back. Use the adjacent X to clear the selected preview, then navigate and refresh: the marker must stay gone while the displayed photo and schedule stay unchanged.
5. Open Settings → Advanced & recovery → Activity & diagnostics. Refresh, filter and
   download the log. Stop and restart the standalone app and confirm history remains.

Use the demo for navigation, framing and diagnostics. Test physical output,
Wi-Fi recovery and reboots on a [Raspberry Pi with an Inky panel](../release/README.md#raspberry-pi-acceptance-drill).

## Automated verification

```sh
uv sync --locked --all-groups
uv run poe check
npm ci
npx playwright install chromium
npm run test:browser
```

Browser checks launch and stop their own temporary local demo. They run with one worker because
all browser projects share that demo’s preview, framing and hidden-photo state. Failure screenshots and
traces are written under ignored `test-results/`. These checks do not start the persistent
standalone session described above.

## Collections, replay and offline recovery

1. In Frame settings, open Albums. Combine Quiet places, By the water and
   Waiting for photos. Search between ticks and check the selected names and
   count. Expect six unique photos because the second album overlaps the
   first and the third is empty. Try the long album name on a phone.
2. Add Travel diary. In Photos, filter by that album and go to page two.
   Open the undated photo, save framing, hide it and use Undo. Check the page
   and filter survive. Filter by Waiting for photos and check the empty state.
3. Choose Show now. Once it completes, follow Recently displayed from Frame.
   Try Show again after changing framing and check for one new event with the
   current layout. Check keyboard focus, the mobile dock and both themes.

Run the deterministic integration test and the synthetic measurement separately.

```sh
uv run pytest tests/test_offline_collection.py tests/test_collection.py tests/test_rotation.py
uv run python scripts/measure_collection.py
```

The tests use temporary data, a fake provider and simulated output. They restart
with the same files, advance the clock, damage or evict images and reconnect
with changed memberships. The benchmark uses separate processes for online
preparation and offline restore. The OS file cache can be warm. Restore includes
reading settings, loading the catalogue and checking availability. It excludes
imports, hardware discovery and network time.

On Linux 7.0 x86-64 with Python 3.12.16 and Pillow 13.0.0, two albums of
2,000 and 4,000 photos shared 1,000 IDs. The fixture reused a 256 × 192 JPEG
under 5,000 distinct IDs, totalling 188,620,000 source bytes. With a 100 MiB
cache and prefetch count of 30, preparation took 4.83 seconds and peaked at
70,520,832 bytes RSS. It made 5,000 image requests. All 30 cached images
(1,131,720 bytes) were available after a 0.256 second restore, which peaked
at 68,284,416 bytes RSS. Data files totalled 2,357,400 bytes and occupied
2,584,576 bytes on disk. Full-resolution photos, a cold SD card and the
physical display need separate measurement.

## Pi and Inky checklist

These checks require hardware and remain outstanding. Use a test frame with
a backed-up data directory and a read-only Immich key.

- [ ] Confirm panel detection, native dimensions, colours, orientation, crop
  and matte on a real refresh. Check the panel against its preview and the
  new history event. Confirm a failed output records no successful turn.
- [ ] Prepare overlapping albums larger than the cache. Record the ready
  count, last sync, free disk space and peak memory with real originals.
  Disconnect Immich, shut down cleanly and power cycle offline. Check the
  Pi clock, service startup, UI, history and several scheduled panel changes.
- [ ] Check zero and one usable photo. The current image should stay on the
  panel without redundant writes. Try replay with an evicted original.
- [ ] Exercise A–D, a remapped button, held presses, a busy panel and a
  button press as the timer falls due. Confirm one write and one event.
- [ ] Keep a photo through a reboot. Use Show again and a button while
  paused. Confirm the pause survives, then resume and check the next slot.
- [ ] Change membership in Immich and reconnect. Check automatic retry,
  shared photos, removal of stale links and retained framing. Confirm
  missed slots cause no burst of writes. Repeat after restarting mid-round.
