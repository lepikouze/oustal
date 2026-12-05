# Third-party notices

- **DM Sans** (fonts in `oustal/static/fonts/`): SIL Open Font License 1.1 — see `oustal/static/fonts/LICENSE-DM-Sans.txt`.
- **Lucide** icons v0.446 (`oustal/lucide.json`): ISC License — see `oustal/LICENSE-lucide.txt`.

Python libraries installed in the core image (`requirements.txt`) for the Calendar app (lot 4), used as published:

- **icalendar** 7.3.2 — BSD 2-Clause License (reading and writing iCalendar for CalDAV, ICS subscriptions and the
  subscribe link). It installs **tzdata** (Apache License 2.0) and **typing-extensions** (PSF License).
- **python-dateutil** 2.9.0.post0 — Apache License 2.0 / BSD 3-Clause (dual) — repeat rules (RRULE). It installs
  **six** (MIT).
- **holidays** 0.109 — MIT License (public holidays by country).

For the Meals app (0.5.4, core API 1.9):

- **Pillow** 12.0.0 — MIT-CMU License (the historical PIL licence, permissive) — recipe photos are opened within a pixel
  budget, turned upright, reduced and re-encoded as JPEG without metadata. The wheels bundle libjpeg-turbo, libpng,
  zlib, libwebp, libtiff, openjpeg, freetype, lcms2 and others under their own permissive licences (listed in Pillow's
  distribution).

For tests only (`requirements-dev.txt`, never in the image): **Radicale** 3.9.2 — GNU GPL v3, a CalDAV server started
in a temporary folder by the sync tests and the end-to-end journey; it installs defusedxml (PSF), libpass (BSD) and
vobject (Apache 2.0).
