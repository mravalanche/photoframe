# Use Photoframe

Follow the [first-photo walkthrough](../README.md#show-your-first-photo) to connect
Immich and select your album. **Frame** shows the current photo and controls
rotation. **Photos** is where you browse, frame and hide photos. **Settings**
contains the provider, display hardware, updates and recovery controls.

## Change album or schedule

Go to **Frame → Frame settings → Album** and choose **Refresh albums**. Select an
album and confirm with **Use album**. Photoframe prepares eligible photos in the
background. The activity bar shows progress and reconnects to the job when you
reopen the page. **Cancel loading** stops after the current photo request. You
can also confirm another album to replace the pending job. The current album and
photo stay in place until the replacement is ready. Other settings changes wait
until preparation finishes.

In **Schedule & orientation**, set landscape or portrait, album order or shuffle,
and an interval, daily or weekly schedule. Use the slider for common intervals
or **Custom interval** for a duration from 30 seconds to 30 days. The preview
shows the next update in the frame's timezone, which defaults to
`Europe/London`. You can set another IANA timezone in `[device].timezone`
in [settings.toml](operations.md#data-and-reset) with Photoframe stopped.

Choose **Keep this photo** on **Frame** to pause rotation for 1, 6 or 24 hours,
until a date and time in the frame's timezone, or until you choose **Resume
rotation**. The pause survives restarts. **Next photo**, **Show now** and the
display buttons can replace the photo during a pause. Resuming skips missed
updates and waits for the next scheduled change.

## Frame or hide a photo

The **Photos** mosaic shows uncropped thumbnails. Open one to preview how it
will fit the panel. **Fill frame** crops the edges. **Show whole photo** keeps
the image intact and fills the surrounding area with **Soft photo**, **Colour
wash**, **White** or **Black**. The gallery key explains the framing marks.
Choose **Save framing** to keep a per-photo layout, **Show now** to display the
preview, or **Start rotation here** to change where rotation resumes.

Change **Frame → Frame settings → Default photo layout** to update every photo
that follows the default, including new arrivals. To replace custom layouts
across the album, open **Photos → Photo layouts** and use **Set all layouts**.
Hidden photos stay hidden.

**Hide from this frame** excludes a photo from rotation. Use **Undo** or restore
it from **Hidden from this frame**. If the hidden photo is already on the panel,
it stays visible until the next update. Framing and hiding are local choices.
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

## Refresh photos or change Immich credentials

Use **Photos → Refresh photos & thumbnails** after adding or replacing photos in
Immich. Photoframe retries images it previously could not prepare and refreshes
browser thumbnails. [Diagnostics](diagnostics.md) can help when photos are
missing or refresh fails.

The API key is stored locally and is never shown again. A different server
requires a new key. Changing the server or key clears the selected album,
hidden-photo choices and local cache.

On a compatible Inky Impression, the physical buttons can also navigate photos.
See [display button assignments and compatibility](operations.md#display-buttons).
