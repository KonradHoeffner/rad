# Exporting the raw data

Put raw exports in `imports/`. Everything there is ignored by git except the
placeholder `.gitkeep`. Do not move raw exports elsewhere in the repository.

## Strava

Request the archive in Strava under **Settings → My Account → Download or delete
your data → Request your archive** (wording varies slightly). Strava emails a
download link; the archive normally contains `activities.csv`, `activities/`
with GPX/FIT/TCX files, and other account data.

Save the zip as e.g. `imports/strava_export.zip`. The importer reads the zip
directly, so there is no need to unpack it. Only activities of the selected year
and cycling types are imported.

The bulk export does not always contain bike/gear labels. After importing, check
the importer output for:

- `gear labels not mapped to bikes yet`
- rides with `bike: unknown`

If the export lacks gear data entirely, bike assignment will rely on rules and
manual corrections in `bikes.yaml`.


## intervals.icu (Polar / device recordings)

Set the personal API key as `INTERVALS` in your shell environment (do not commit
it or pass it on the command line):

```sh
source ~/.zshrc.local
./rad sync-intervals --year 2026
./rad import-intervals --year 2026
./rad fill --prune-covered
```

`sync-intervals` fetches activity metadata and gear, and downloads FIT files for
non-Strava cycling activities to `imports/intervals/fit/`. It deliberately does
not use Strava-sourced intervals.icu entries, which are API stubs without route
data. `import-intervals` turns the downloaded FIT tracks into `source: intervals`
recorded activities. The raw intervals.icu gear is kept under `intervals` for
reference only and is not used for automatic bike assignment.

## Google Maps Timeline

Timeline is now stored on the phone, not in the Google account. The export is
made on each phone and contains **only that phone's** Timeline history.

### Android

1. Open the phone's **Settings** app (not the Google Maps app).
2. Go to **Location → Location services → Timeline**. If those entries differ,
   search Settings for “Timeline”.
3. Tap **Export Timeline data → Continue**.
4. Choose a storage location (e.g. Downloads or Drive), tap **Save**, and wait
   for the “Export complete” notification.
5. The file is usually named `Timeline.json` (the exact name is not guaranteed).

### iPhone / iPad

1. Open **Google Maps**, tap your profile picture → **Settings → Location &
   Privacy** (some versions call it **Personal content**).
2. Tap **Export Timeline data**.
3. In the share sheet choose **Save to Files**, pick a location, tap **Save**.
4. The file is named `location-history.json`.

### Getting it onto the computer

Copy the exported file into `imports/`, e.g. `imports/Timeline.json`. If you used
more than one phone during 2026, export from each phone and put all files in
`imports/`; pass all of them to `import-timeline`.

Google Takeout Timeline archives from before the on-device migration are also
supported (`timelineObjects` format). They can be passed alongside the phone
exports.

### What the parser expects

The importer auto-detects:

- current Android object with `semanticSegments`
- current iOS top-level JSON array with `visits` / `activities` / `timelinePath`
- legacy Takeout object with `timelineObjects`

Only `CYCLING` activity segments are used. Cycling segments separated by a short
stop (default ≤ 45 minutes and ≤ 150 m) are merged into one ride. The imported
distance is kept only as a reference; the canonical route is reconstructed and
corrected later against OpenStreetMap bicycle routing.

If the export has no `CYCLING` segments at all, check the activity-type counts
printed by `./rad import-timeline`; Timeline may have classified rides as
another mode. Those cases need a review before importing.
