# Displayed photo metadata and location plan

These are design notes from before implementation. For current controls, see
[View photo details and location](using-photoframe.md#view-photo-details-and-location).

The implementation uses the web Frame view on phones and desktops, an opt-in local location
display, and an in-app OpenFreeMap popup with the exact pin drawn in the browser. The Inky
caption and external map link below were considered during planning.

Show the photo's date below its filename in the **On frame** card. Give viewers access to the
available time, camera and dimensions through **Photo details**. A frame owner can enable location
details for their trusted household network. Viewers can then read the place name locally and, when
GPS is available, choose to load a map inside the same dialog.

Ship the local details and an external map link first. Add the optional in-dialog map with
OpenFreeMap and MapLibre as a second increment. Offer a date-only caption on the physical Inky
panel as a separate opt-in after testing on hardware. The browser UI and the e-ink caption serve
different viewing distances and interaction needs.

## Frame experience

| Surface | Proposed interaction |
| --- | --- |
| Desktop | Put the date and a quiet **Photo details** button under the filename. Keep **Next update** to the right. Use the existing card header, leaving the image clear and giving the render status room in the canvas. Open a centered dialog up to about `42rem` wide. |
| Mobile | Let the header wrap into a stack at narrow widths, with the date and details together. Give **Photo details** and dialog controls at least a `2.75rem` touch target. Use a near-full-width bottom dialog with a visible Close button, safe-area padding and internal scrolling in short or landscape viewports. Keep attribution visible while the map is visible. |
| Physical Inky panel | Default to the photo alone. The optional caption shows only the date in a high-contrast strip at the edge. Apply the caption at the final native size after fit/fill and before palette conversion. Evaluate the strip on the smallest supported panel and both orientations. Use the same composition for any preview of the pending panel output and for the completed snapshot. Apply the setting on the next successful render. |

- Use a semantic `<time>` and the existing `pf-metadata` role for a date such as **Photo date ·
  14 Jul 2024**. Use the Frame's 24-hour display convention for the time in details. Omit unavailable
  values in the header and in details. Hide the details button when the only available fact is the
  date already in the header. Show camera make/model and source dimensions as short labeled rows.
- Put **Show photo location** in a **Photo information** disclosure in Frame settings. Default it
  to off. With the setting on, put a short locality such as **Whitby, United Kingdom** next to the
  date when space allows and let it wrap on mobile. Repeat it in details when a map is available.
  For a place name without GPS, show the text alone. For GPS without a place name, show recorded
  coordinates in details. A photo without place or GPS has no location row or map action.
- Show the originating filename in the dialog and make the location understandable as text. Open
  the dialog locally, then offer **Load map** with one sentence explaining that the provider receives
  requests for the area being viewed. Show a loading state, then a single pin, zoom controls and
  attribution. Keep place/coordinates and **Open area in OpenStreetMap** available if map loading
  fails, the browser lacks WebGL, or the app is reachable without internet. Retry on request.
- Use the shared native dialog with a visible focus ring, Escape and a visible Close action. Let
  users reach the text, map controls and external link by keyboard. Require intentional map gestures
  so wheel and touch scrolling can move through the dialog. Respect reduced motion and use the
  active Photoframe light/dark theme. The map augments the text, which remains usable with assistive
  technology and in the loading and error states.

## Metadata source and display rules

Implement an optional, validated display metadata record on the provider-neutral `Photo` in
[`models.py`](../src/photoframe/models.py). Keep the existing `taken_at` sorting contract. The
record needs a photo date/time with its precision and source, optional camera make/model and a
location with independent locality text and a complete GPS pair. Reuse the existing dimensions.
Unknown values remain null. Store the normalized fields required by the UI.

In [`ImmichProvider`](../src/photoframe/providers/immich.py), extend the existing album ingestion
to read `exifInfo` on legacy embedded assets and request `withExif` in the paged metadata search.
Check both supported response paths using fixtures. Respect the existing album and response-size
bounds and use smaller pages if the added fields make responses exceed those bounds. Catalog
refresh supplies metadata for existing albums through the normal path. A missing or inaccessible
EXIF block can produce a photo with partial details. This design uses the existing provider fetches
and original-image pipeline, so Frame polling and rotation require zero extra metadata requests.
[Immich asset response](https://github.com/immich-app/immich/blob/main/server/src/dtos/asset-response.dto.ts),
[Immich EXIF response](https://github.com/immich-app/immich/blob/main/server/src/dtos/exif.dto.ts),
[Immich search DTO](https://github.com/immich-app/immich/blob/main/server/src/dtos/search.dto.ts)

- **Date and time.** Prefer the wall-clock value in Immich's `localDateTime` for display. A wire
  `Z` on this field conveys the local clock reading. If it is missing or malformed, use a valid
  `exifInfo.dateTimeOriginal` with a trustworthy capture timezone or offset, or label an explicitly
  UTC value as UTC in details. Preserve the recorded day when the frame or browser is in a different
  zone. Withhold a timezone label when the offset is unknown and show the date alone when time is
  unavailable. Immich can synthesize its original date from file timestamps, so label the UI
  **Photo date** and describe it as the date reported by Immich. Reserve **Taken** for a source that
  carries reliable capture provenance. Treat top-level upload and file timestamps as ordering inputs
  only. [Immich date extraction](https://github.com/immich-app/immich/blob/main/server/src/services/metadata.service.ts#L934-L990)
- **Location.** Prefer Immich's `city`, `state` and `country`, trimming duplicates to a compact
  locality. Immich already resolves these locally with GeoNames. Use this result even with external
  internet blocked. Validate a paired, finite numeric latitude and longitude within ±90° and ±180°.
  Treat Immich's `(0, 0)` missing-value sentinel as absent and accept points with one zero axis.
  Discard malformed optional fields individually and escape bounded provider text before rendering.
  Retain valid polar coordinates as text when the selected basemap projection cannot display them.
  [Immich reverse geocoding](https://docs.immich.app/features/reverse-geocoding/)

If a common supported Immich response lacks EXIF data, measure how often the existing provider
paths deliver insufficient details before adding a fallback. A later fallback can read verified
EXIF from an original already being prepared or cached. Keep it best-effort within the existing
image limits and give provider-edited values precedence. Album-wide original downloads and public
reverse geocoding would add latency, traffic and privacy costs for this feature.

## Match details to the completed render

1. Use the `displayed_photo` selection in [`workspace_context`](../src/photoframe/web/routes.py)
   for the date and details, and prefer the token-validated snapshot. Both manual and scheduled
   completion callbacks already call `record_display_snapshot()` in
   [`RuntimeService`](../src/photoframe/services/runtime.py). Capture the same source/account, photo
   and render revision that delivered the pixels. Promote metadata only on successful completion.
   Keep the prior record through previews, in-flight or failed renders, hiding and album switches.
2. Introduce an optional owner-only displayed-metadata record in existing persisted refresh state,
   keyed by the render revision and source scope. After atomically replacing the snapshot file,
   commit the revision, encoded PNG digest and associated metadata together. Verify the digest
   against the file on read and omit metadata when the pair cannot be validated. Reuse validation
   while the file and revision are unchanged to keep polling cheap. Keep older snapshots readable
   with their basic display identity. The next successful scheduled or manual render supplies the
   new record. Clear it on provider/account replacement and factory reset.
3. The current snapshot embeds `Photo.model_dump_json()` as PNG text and `/photos/displayed`
   serves those bytes. Replace generic serialization with the minimum allowlisted render identity
   in private state and write a pixel-only served PNG. Preserve legacy file reads and strip legacy
   internal chunks on the web path. Version the displayed image URL with the opaque render
   revision and validate/send the same read of the image, so a concurrent refresh cannot serve a
   new photo under an old caption. Verify the provider preview/thumbnail and prepared-preview
   paths also return metadata-free image bytes. Strip metadata on any path that forwards it,
   preserving orientation and existing bounded decode behavior.
4. Render the compact header in [`_frame_status.html`](../src/photoframe/templates/_frame_status.html),
   which polls every 15s and every 1s around a render. Mount the shared dialog in the persistent
   Frame shell in [`index.html`](../src/photoframe/templates/index.html), outside `#frame-status`
   and `#workspace`. Fetch a same-origin, `no-store` details fragment only when requested. Validate
   the requested render revision and location setting on the server, and return **The frame changed.
   Open Photo details again.** for an obsolete trigger. Pass only the display fields required
   by that view. Use the same disclosure on the Photos side later if its editor needs metadata.
5. Once opened, pin the dialog to its original photo while the frame continues updating. Dismiss
   it when a poll reports that location was disabled or the provider/account was reset. Ignore
   obsolete responses and remove the map and pending work on close or navigation. Preserve focus
   when HTMX replaces a focused trigger for the same photo. On dismissal, return focus to the
   matching visible trigger, or to the **On frame** region if the frame has since changed.

## Free maps and location privacy

Home Assistant 2026.9 introduced a local proxy/cache for OpenStreetMap tiles. Its 2026.10 redesign
added vector rendering with a dark style, a simpler fallback for older tablets, a desktop overview
and a mobile sheet. Version 2026.12 added a handoff to an external navigation app. Photoframe can
use the same interaction ideas for a single photo. Home Assistant's tile cache serves recently
viewed areas during brief outages, and is part of its own installation.
[Home Assistant map tiles](https://www.home-assistant.io/integrations/map_tiles/),
[2026.10 map redesign](https://www.home-assistant.io/blog/2026/10/07/release-202610/#a-whole-new-map),
[2026.12 navigation](https://www.home-assistant.io/blog/2026/12/02/release-202612/)

| Option | Decision |
| --- | --- |
| OpenStreetMap website link | Ship with local details. It needs no API key or client library. Use the rounded area in the map URL, with a no-referrer external link and no prefetch. Explain the handoff next to the link. [OpenStreetMap link format](https://wiki.openstreetmap.org/wiki/Browsing#Other_URL_tricks) |
| OpenFreeMap and MapLibre GL JS | Preferred hosted popup. OpenFreeMap currently offers public vector styles without a key or published view caps. Service is best-effort. Keep the supplier switchable, pin and package the MapLibre JS/CSS/worker in the wheel, and lazy-load it on **Load map**. Choose light/dark styles, preserve visible OpenMapTiles and OpenStreetMap attribution, and validate all style, tile, glyph and sprite hosts before release. Use a known HTTPS profile with an off switch. [OpenFreeMap](https://openfreemap.org/), [integration](https://openfreemap.org/quick_start/), [terms](https://openfreemap.org/tos/), [MapLibre browser support](https://maplibre.org/maplibre-gl-js/docs/guides/v5-to-v6-migration-guide/) |
| Direct OpenStreetMap Foundation tile hosting | Reserve for a future deployment that can satisfy its tile policy, including attribution, request identification, caching and limits on personal/confidential data. Bulk downloads and pre-seeding are prohibited. Home Assistant's setup demonstrates a working design for its own use. [Raster policy](https://operations.osmfoundation.org/policies/tiles/), [vector policy](https://operations.osmfoundation.org/policies/vector/) |
| Local regional PMTiles | Future option for a household that needs a genuinely offline map. A local regional archive and local styles, fonts and sprites can serve the popup with no map-provider traffic. The owner would choose the area and manage storage, updates and coverage. [Protomaps archives](https://docs.protomaps.com/basemaps/downloads) |

For the embedded map, start around a center rounded to one decimal degree and a regional zoom
around 10, lowering the initial zoom when needed to fit the pin in the actual viewport. Cap zoom
at 12 in the hosted mode. Draw the exact pin locally in the browser.
The host and its CDN receive the viewing area through tile indices and can see connection metadata.
Keep precise GPS, photo identifiers, filenames and credentials out of third-party requests. Use
no-referrer where supported, verify the actual request headers and treat panning or zooming as
additional disclosure of the viewport. Use standard browser caching for actively viewed tiles.
Photo rotation, page loads, hovering and opening local details produce zero map traffic. Public
Nominatim has application-wide limits and forbids submitting personal or confidential data. The
local Immich place text or coordinates cover this feature without a public reverse geocoder.
[OpenFreeMap privacy policy](https://openfreemap.org/privacy/),
[Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/)

Photoframe's local access boundary applies to the location setting. Enabling it makes the location
available to anyone who can reach and administer the app, including trusted-LAN clients when LAN
access is enabled. Document this next to the setting. Keep coordinates in owner-only state and in
the explicit, current-photo details response while location is enabled. Ordinary page HTML, polling,
images, diagnostics, exports and logs should carry zero precise GPS data. For requests made while
location is off, the details response includes only the non-location fields.
[Photoframe security model](operations.md#security-model-and-limitations)

## Implementation and verification

1. **Local data and details.** Implement ingestion, token-matched persistence and the Frame dialog.
   Extend the demo provider with synthetic dated, geotagged and untagged photos. Ship the opt-in
   location details and external link. Document the settings and the current-snapshot upgrade path.
2. **Embedded map.** Add the off/OpenFreeMap profile, local MapLibre assets and on-demand dialog
   loading. Use mocked resources in browser tests. Before enabling the profile for a deployment,
   verify current provider terms, attribution, allowed request hosts, and operation on a recent
   phone and an older tablet. Use a public landmark for the live smoke test.
3. **Panel caption.** Prototype the date strip with the mock renderer, then review the actual Inky
   result for fit and fill, portrait and landscape, and light and dark photos. Confirm the chosen
   contrast survives quantization and the caption remains readable at frame-viewing distance.

| Check | Acceptance criteria |
| --- | --- |
| Provider and presentation | Extend `tests/test_immich.py` for legacy embedded assets and paged `withExif`, limits, sparse/malformed fields, GPS boundaries and the zero sentinel. Verify capture-day preservation around midnight, known and unknown offsets, a date without time, unchanged ordering and zero per-photo metadata fetches. |
| Render and upgrade | Extend `tests/test_photo_controls.py` and scheduled-render tests. Cover manual/scheduled success, failed/draft renders, concurrent swaps, hiding, album/provider changes, factory reset, persistence failure and offline restart. Legacy snapshot pixels remain readable and new metadata appears after a successful render. Assert the image, header and location payload identify the same revision. |
| Privacy and failure | Inspect response bytes and decoded image metadata from snapshot, prepared and proxy preview routes. Confirm the default-off path, disabled state after polling and a stale revision yield no location. Intercept outbound requests, including assets and tile errors, and cover offline, timeout, blocked requests, non-WebGL, out-of-projection coordinates and explicit retry. The text and Close action stay usable. |
| Browser layout and access | Extend Playwright coverage at 320, 390, 768 and 1280 CSS px, short mobile landscape and 200% zoom in both themes. Check long filenames/place names, 44px controls, stable Next update and transition layout, safe areas, visible attribution, keyboard and screen-reader names, Escape, focus recovery, touch scroll, a high-latitude pin on a narrow screen and live rotation with an open dialog. Update Frame screenshots and the showcase if a shared variant changes. |
| Packaging and device | Run `npm run build:css`, `npm run test:browser` and `uv run poe check` on implementation branches. Verify the wheel contains any local map assets and that Frame starts and shows details without internet. Confirm the optional caption and image parity on the Pi and Inky panel before enabling the panel setting in a release. |
