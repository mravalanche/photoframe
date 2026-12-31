# Use Photoframe

Follow the [first-photo walkthrough](../README.md#show-your-first-photo) to connect
Immich and select your albums. **Frame** shows the current photo and controls
rotation. **Photos** is where you browse, frame and hide photos. **Settings**
contains the provider, display hardware, updates and recovery controls.

## Change album or schedule

Open **Frame → Frame settings → Albums**. Choose **Refresh albums** to fetch
the latest list. Search by name and tick one or more albums. Your choices stay
ticked when you change the search. Check the selected names and confirm with
**Use album** or **Use 2 albums**, for example.

Preparation runs in the background. Reopen the page to check progress. **Cancel
loading** stops after the current request, or you can confirm a different set.
The previous collection stays in place until all the albums load and at least
one photo is usable. Wait for preparation to finish before changing settings.
The count in rotation includes each Immich photo once, even if it belongs to
several albums. Different photos with the same filename remain separate.

**Album order** runs through the combined collection by capture date, then by
Immich ID. With several albums, **Shuffle** offers two choices.

- **Equal per photo** gives every eligible photo a turn before reshuffling.
  With separate albums of 10 and 90 photos, that gives them 10 and 90 turns
  in 100 scheduled changes.
- **Equal per album** gives each non-empty album a turn per round, drawing from
  its own shuffled photos. Those albums get 50 turns each, so the small one
  repeats sooner. A shared photo counts towards the album that supplied it.

The frame avoids recent repeats across albums. It can defer or skip a turn to
avoid showing the current photo twice. **Next photo** and **Previous photo**
wrap around the collection in album order or a stable shuffled order. Manual
changes affect what counts as recent and leave scheduled shuffle turns intact.
**Start rotation here** sets a new starting point and resets the schedule
anchor. In Shuffle it starts a fresh round.

In **Schedule & orientation**, set landscape or portrait, album order or shuffle,
and an interval, daily or weekly schedule. Use the slider for common intervals
or **Custom interval** for a duration from 30 seconds to 30 days. The preview
shows the next update in the frame's timezone, which defaults to
`Europe/London`. You can set another IANA timezone in `[device].timezone`
in [settings.toml](operations.md#data-and-reset) with Photoframe stopped.

Choose **Keep this photo** on **Frame** to pause rotation for 1, 6 or 24 hours,
until a date and time in the frame's timezone, or until you choose **Resume
rotation**. The pause survives restarts. **Next photo**, **Show now**, **Show again** and the
display buttons can replace the photo during a pause. Resuming skips missed
updates and waits for the next scheduled change.

## Find a photo or show it again

Open **Photos** to browse by month. Choose an album and press **Filter** to
narrow the list. Each page holds up to 36 records, including hidden and
unsupported photos, so hiding a photo keeps the others on the same page.
Undated photos appear under **Unknown date** at the end.

Open **Recently displayed** from **Frame** or **Photos**. It lists the last
50 successful displays, newest first, in the frame’s timezone. It includes
button presses and simulated displays. Previews and failed attempts never
appear. **Show again** uses the current framing. Hidden photos and photos
outside the collection disappear from the list.

## Frame or hide a photo

The **Photos** mosaic shows uncropped thumbnails. Open one to preview how it
will fit the panel. **Fill frame** crops the edges. **Show whole photo** keeps
the image intact and fills the surrounding area with **Soft photo**, **Colour
wash**, **White** or **Black**. The gallery key explains the framing marks.
Choose **Save framing** to keep a per-photo layout, **Show now** to display the
preview, or **Start rotation here** to change where rotation resumes.

Change **Frame → Frame settings → Default photo layout** to update every photo
that follows the default, including new arrivals. To replace custom layouts
across every selected album, open **Photos → Photo layouts** and use **Set all layouts**.
This also changes photos outside the current filter and page.
Hidden photos stay hidden.

**Hide from this frame** excludes a photo from rotation. Use **Undo** or restore
it from **Hidden from this frame**. If the hidden photo is already on the panel,
it stays visible until the next update. Framing and hiding apply across all memberships on this frame.
Your originals in Immich stay intact.

## View photo details and location

The date under **On frame** comes from Immich. **Photo details** shows available
time, camera and dimensions for the last photo that successfully reached the
frame.

Location starts off. Enable **Show photo location** under **Frame → Frame
settings → Photo information** only if everyone who can reach Photoframe may see
the recorded place and coordinates. With GPS coordinates in map coverage,
**Load map** opens a map in the dialog and sends requests for the viewed area to
OpenFreeMap. Place names and coordinates can be read without loading a map. The
physical panel continues to show the photo.

## When Immich is offline

Check the number **available offline** and the last sync on **Frame** before
disconnecting. After a successful sync the frame can restart offline and
rotate through the usable photos still on disk. A recent thumbnail does not
reserve its original. If **Show again** is unavailable, reconnect and choose
**Refresh photos & thumbnails**.

If only the current photo is available, or none are usable, the panel keeps
its picture. Photoframe retries automatically. It skips missed changes when
the connection returns. See [refresh and cache settings](operations.md#monitoring-refresh-and-cache).

## Refresh photos or change Immich credentials

Use **Photos → Refresh photos & thumbnails** after adding or replacing photos in
Immich. Photoframe retries images it previously could not prepare and refreshes
browser thumbnails. [Diagnostics](diagnostics.md) can help when photos are
missing or refresh fails.

The API key is stored locally and is never shown again. A different server
requires a new key. Changing the server or key clears the selected albums,
framing and hidden choices, display history and local photo cache.

On a compatible Inky Impression, the physical buttons can also navigate photos.
See [display button assignments and compatibility](operations.md#display-buttons).
