# App log

Changes to the damage-assessment app (`app/`), newest last. Model experiments are in `experiment_log.md`.

## A01 MVP: scene + damage map, building inspector, summary + priority zones (2026-10-29)

**Scope (user choices):** both model families selectable, the first three features, VM + SSH tunnel, React.

**Backend** (`app/api/`, FastAPI):
- `engines.py`: the crop classifiers (`clf_B` = B_r18_official, `clf_A` = A_r18_official) and full-image U-Nets
  (`unet_post` = S_r34_post; `unet_early` = S_r34_early, listed once its run has test results). CPU inference with
  2 torch threads and one inference at a time, so it never competes with training for the GPUs.
- `scenes.py`: catalogue of the 763 hold-split scenes that contain buildings (of 933 hold pairs) (true class counts, dates, pixel size, centre).
- `zones.py`: summary (counts, coverage, needs-review, severe share, check against xBD labels) and priority zones
  (DBSCAN over major/destroyed centroids, 30 m, min 3; priority = 3·destroyed + 2·major + 0.5·minor; isolated severe
  buildings kept).
- `service.py`: assessments as GeoJSON-style records (plan §10 fields), cached in `runs/app/assessments/`, with the
  model's run, checkpoint, epoch and git commit; U-Net pixel damage map as a PNG overlay.
- `main.py`: `/api/models`, `/api/scenes`, `/api/scenes/{id}` (+ `/image/{pre|post}`, `/buildings/{uid}/crop/{pre|post}`),
  `POST /api/assess`, `/api/assessments/{id}` (+ `/summary`, `/damage-map`); serves the React build at `/`.
- `src/data.py` refactor: crop geometry and image preparation moved into `crop_box`, `prep_image`, `model_input`,
  shared by training and the app.

**Frontend** (`app/web/`, React 18 + TypeScript + Vite + Leaflet, deck mockup styling): scene list with true damage
mix, model selector, damage map over the 1024 px image (before/after, xBD-truth outlines, errors only, zones, U-Net
pixel map), summary panel (KPIs, check vs xBD with confusion matrix, priority zones that zoom the map, provenance),
building inspector (before/after crops, probability bars, review status, xBD label, location).

**Verification:**
- Classifier parity: app probabilities equal the saved evaluation predictions of B and A on 3 hold scenes each
  (same class for every building, max difference < 0.001).
- U-Net parity: the app's scene xView2 score equals `seg_benchmark.evaluate` exactly.
- Zones (synthetic clusters + isolated building) and every API route tested (pytest, 8 tests passing).
- `tsc --noEmit` and `vite build` pass.

**Run:** `app/scripts/app.sh` (uvicorn on 127.0.0.1:8000), then on the Mac `ssh -N -L 8000:127.0.0.1:8000 EnviroSense`
and open http://localhost:8000. Queued after E12 by `app/scripts/next_app.sh` (pre-computes demo scenes first).

**Known limits:** probabilities are uncalibrated; the review threshold (0.6) is a placeholder; demo scenes come from
xBD hold tiles (unseen tiles, but the same events as training); no report export, review queue, routing or agents yet.

## A02 UI redesign (2026-10-29)

**Why:** the first UI read as generic AI output: a dark navy and cyan theme, a row of status chips, uppercase
eyebrow labels on every section, a side-tab accent on the selected row, six equal-weight KPI cards, floating
button clusters on the map and permanent labels on every zone. Impeccable's published anti-pattern list was used as
the checklist (the plugin itself is not installed here).

**Change:** light, neutral, map-first layout; saturated colour only for damage data (muted green, amber, orange,
red ramp). Header reduced to a breadcrumb and the model picker. Scene list: search, disaster filter, sort, plain rows.
Right panel: one headline figure (buildings with major damage or destroyed), one distribution bar, a plain class
table, priority areas as a ranked table, agreement with xBD as a few figures and a shaded confusion matrix. Map:
Before/After switch and a single Layers menu; only the five highest-priority areas are outlined and numbered.
Checked in the browser at 1440 × 900 on Santa Rosa and Harvey tiles.

## A03 Situation report (2026-10-29)

**What:** one-click report per assessment, `api/report.py`. Formats: printable HTML (A4, "Print or save as PDF"),
Markdown download, and a map figure (after image with assessed damage and the five priority areas numbered).
Routes: `/api/assessments/{id}/report.html`, `/report.md`, `/report-map.png`. "Situation report" and "Markdown"
actions at the top of the summary panel.

**Content:** draft status (analyst review required before external use), a summary built only from the numbers,
area and imagery (tile extent, centre, dates, pixel size), damage by building, priority areas with centre
coordinates, isolated severe buildings (first 10), buildings needing review (lowest confidence first, first 15),
method and limits (model, run, checkpoint, epoch, commit; uncalibrated scores; imagery-only damage classes; no road,
casualty or population information; agreement with xBD where labels exist).

**Safeguards:** every figure comes from the stored assessment; the report refuses to render (HTTP 500) if class
counts do not add up to the building total; small non-zero shares show as "<1%".

**Verification:** `tests/test_report.py` (numbers match the record, inconsistent counts refused, all three routes
render); 8 backend tests pass; report checked in the browser for Harvey tile 00000149.

## A04 Footprint-free area alerts (2026-10-29)

**Why:** the per-building view depends on a building inventory (xBD outlines), which does not exist for a real
disaster area, and responders need one alert per affected area, not per building.

**What:** "Area alerts" mode, now the default (`api/alerts.py`, `service.assess_area`, `POST /api/assess-area`).
The full-image U-Net marks building pixels and damage; connected building pixels become structures (derived per
run, never stored as an inventory). Severe-damage pixels are grown by 15 m so damage within 30 m joins one area; an
area raises an alert if it holds >= 250 m2 of severely damaged roof; severity is high when >= 50% of the building
area there is severely damaged. Each alert: stable ID, centre lat/lon from the image georeferencing, outline,
severe roof area, share, extent, structure counts, status "draft: analyst review required". xBD outlines are used
only for a separate benchmark check (buildings found, detection precision). The per-building view remains as
"Building check".

**Design change during build:** the first version clustered structure centroids (DBSCAN); the U-Net merges rows
of touching houses into one structure (Santa Rosa: 271 buildings -> 54 structures), which split a burnt
neighbourhood into 4 small alerts and 41 isolated blobs. Clustering damage areas instead gives one high alert for
that neighbourhood.

**Also:** alert-based situation report; evidence crops for any feature (`/api/assessments/{id}/features/{fid}/crop/{phase}`);
fixed `scripts/precompute_demo.py`, whose quotes had been stripped when it was created (it would have crashed after E12).

**Verification:** synthetic alert tests (grouping, threshold, severity, stable IDs), area report test, full suite
14 passed; checked in the browser on Santa Rosa (1 high alert) and Palu (6 alerts: 4 high, 2 medium).

## A05 Geographic map view (2026-10-29)

**What:** an Image | Map switch on the map (`web/src/components/GeoMap.tsx`). Map shows an OpenStreetMap
basemap with the satellite tile placed by its own georeferencing (GDAL geotransform, EPSG:4326), detected
structures and numbered alert areas in real coordinates, and every other tile of the set as a dot at its location
(coloured by its xBD damage share; click to open). Scenes now carry their centre coordinates and geotransform.

**Note:** placement uses the image geotransform; the label files' own lon/lat polygons differ from it by ~9 m
(audit), so outlines may sit a few metres off OSM features. OSM tiles are fetched by the viewer's browser
(attribution shown).

**Access:** the local tunnel now uses port 8765 (`ssh -N -L 127.0.0.1:8765:127.0.0.1:8000 EnviroSense`, then
http://127.0.0.1:8765), because a Docker container on the Mac already listens on 8000.

**Verification:** build passes; checked in the browser on Santa Rosa: tile aligned with surrounding OSM streets,
alert area drawn, overview dots for the other Santa Rosa tiles.

## A06 - Upload workflow (after image -> before image -> alerts)
- Upload an after image (GeoTIFF, or PNG/JPEG with corner coordinates) plus name, disaster type and optional event date (`POST /api/uploads`; processed one job at a time on CPU in a background thread; `GET /api/uploads[/{id}]` for status).
- Before image: uploaded by the user, or found by location in the xBD before-image archive (STRtree over 11k georeferenced pre tiles, captured before the event date), mosaicked onto the after image grid (`api/archive.py`, `api/imagery.py`).
- Alignment check: phase correlation on smoothed, halved images (raw phase correlation failed on JPEG copies); offsets of 1.5-48 px are corrected, weak peaks are reported as unmeasurable. xBD pairs themselves are 1-25 px misregistered.
- Inference: tiled 1024 windows with overlap (`UNetEngine.predict_large`, equal to `predict_maps` on one tile); pre+post where the before image covers the ground, post-only elsewhere. Alerts code now takes any pixel->lon/lat function and image size.
- UI: Benchmark tiles | Uploads tabs, upload dialog, before-image section (source, coverage, offset), size-aware image and map views.
- Tests: 19 passing, including upload-vs-benchmark parity, archive lookup, injected 8 px offset, JPEG upload via API.
- Samples: `scripts/make_sample_uploads.py` -> runs/app/samples (GeoTIFF, JPEG + corners, offset GeoTIFF).

## A07 - Map and Before/After views
- Map view shows damage on the street map: the satellite photo is now an optional layer ("Satellite image" in Layers, off by default); alert areas are filled by severity; the assessed tile extent is a dotted frame.
- Before/After: damage colours appear only on After. Before shows the buildings the model found as neutral blue outlines (and hides alert areas), so the two views no longer look like the same result on different photos.
- index.html is served with no-cache, so a new build shows on the next reload.
- The default model is the best test score (E14 Siamese, 0.591); E14 is registered as unet_paired_ext.

## A08 - Pair upload with coordinates, metadata file, demo set
- The before image can carry its own corner coordinates (`before_west/south/east/north`); a plain before image with no coordinates of its own and no after-image corners is refused with a clear message.
- Upload dialog reads an optional `metadata.json` (name, disaster type, event date, after/before corners) and fills the form; corner inputs for the before image with a "Same as after image" shortcut.
- `scripts/make_demo_set.py` builds `demo_set/`: eight xBD hold scenarios, each with `pre/post.tif` (embedded georeferencing), `pre/post.jpg`, `metadata.json`; README with the demo walkthrough and truth for the presenter. `scripts/run_demo_set.py` pushes every scenario through the upload API (GeoTIFF or JPEG route).
- Checked end to end on all eight scenarios (E14 model). GeoTIFF and JPEG routes measure the same before/after offset; JPEG compression changes structure counts.

## A09 - Alignment, learned registration, review and export, events, large areas (2026-11-02)
**Mask alignment (measured first, then fixed).**
- xBD label outlines fit the *before* image (median 0.8 px from its building edges) and not the *after* image (median 2.0-2.6 px, 90th percentile 7-9 px); the pre and post files carry identical geotransforms (`scripts/measure_alignment.py`, hold split, 188-562 tiles). The offset is local (building lean, different pass), not one shift per tile: the global shift from phase correlation is uncorrelated with it (r about -0.1) and applying it made things worse. Model masks follow the label frame; on the after image they sit a median 1.3 px (90th percentile 3.1 px) from roof edges (`scripts/measure_masks.py`).
- Outlines were traced through pixel centres and drawn on pixel edges, so every detected structure sat half a pixel up and left of its mask, with up to 1 px more from simplification. Now traced at 4x resolution (`alerts.outline`), simplified to 0.5 px, centroids and alert areas in the same convention; the stored outlines reproduce the predicted mask with IoU 0.998 (`scripts/check_outlines.py`). The report figure draws with sub-pixel precision.
- Rotated geotransforms (UTM uploads, grid turned a few degrees against north): the street-map view drew the image as an axis-aligned rectangle while the outlines followed the rotation, a mismatch of tens of metres at the corners. The map now uses a north-up copy of the image and damage map made with the same geotransform (`api/geoimage.py`, `GET /api/assessments/{id}/geo/{layer}`), with the fit error of the linear lon/lat approximation recorded (0.03 m on a 1.2 km UTM image). Layers menu: image opacity slider to compare the image with the street map.
- Not established: the absolute error of the georeferencing against the street map. OpenStreetMap outlines for the Santa Rosa tile (237 footprints) gave no clear overlap peak (IoU 0.17), so no number is claimed.

**Learned registration** (`api/registration.py`): DISK keypoints + LightGlue matching (kornia, Apache-2.0) -> RANSAC similarity (shift, rotation, zoom) -> accepted when at least 15 matches agree over enough of the image; SIFT as second method; phase correlation as last resort. Applied only when significant (0.15 degrees, 0.2% zoom or 1.5 px), then a residual phase-correlation step. Images larger than about 1.6k px are matched at full resolution in up to four 1280 px windows (a 3072 x 2048 mosaic: 2609 matches, 494 agree, 3.6 min on the contended CPU). Reported in the Before image panel and the report. On a burnt-out neighbourhood almost nothing is left to match (51 matches, 4 agree) and the app says so instead of guessing. Scenario `09_misregistered-before` (rotated 3 degrees, zoom 3%, shifted 11 m) is recovered as +3.26 degrees, zoom -2.8%, 11.2 m. `scripts/eval_registration.py` measures repeatability across tiles.

**Alert review and export** (`api/reviews.py`): per alert Confirm / Needs information / Dismiss with a note, stored next to the model output (`runs/app/reviews`); dismissed alerts leave the map and the report; alert table, review card, counts. Export: alerts as GeoJSON or CSV (with review status, notes, context flags), detected structures as GeoJSON.

**Upload management:** rename or correct type/date, delete (with results, caches, reviews); refused while processing.

**Event view** (`api/events.py`, `EventView.tsx`): all tiles of a disaster on one street map with their alerts, tiles ranked by severely damaged roof, xBD counts alongside for scoring, rank agreement. An event has 40-130 tiles at about a minute each on this server, so assessing runs as batches of 10 or 25 spread over the event.

**Large areas:** uploads up to 8192 px a side (about 4 km at 0.5 m) are processed in bands of 1024 px windows with uint8 probabilities (`UNetEngine.predict_stream`, equal to `predict_large` within quantisation), with block progress. Before-image coverage gaps use the post-only model per window.

**Priority context** (`api/context.py`): hospitals, clinics, schools, fire and police stations and main roads from OpenStreetMap (Overpass, fetched in the background, cached): facilities inside the alert, nearest hospital, facilities within 1 km, distance to a main road, flags in the alert card, report and exports; facility markers on the map. Overpass takes up to a minute and may be unreachable; alerts then show without context.

**Other:** E15 (misalignment-trained Siamese U-Net) appears in the model list when its training run has finished; loading state no longer sticks when switching between tiles, uploads and events; stress scenarios `09_misregistered-before` and `10_utm-rotated-grid` (`scripts/make_stress_set.py`).
**Tests:** `tests/test_features.py` (outline convention, north-up placement, registration, review and export, report, upload edit/delete, streaming inference, events) plus the earlier suite.

## A10 Map offset (Align)

xBD tiles carry an approximate geotransform. On Hurricane Harvey tile 5 the OpenStreetMap building outlines sat about 20 m from the roofs in the image (a 40 px window of edge matching gave 11 m east / 16 m north, the app's own measurement 14 m east / 23 m north; the two disagree by about 5 m, so a measured offset is good to a few metres, not better). The model's outlines always fit the image, so the fix moves image, outlines and alerts together on the street map.

- `api/geocal.py`: `set_offset` translates every longitude/latitude field of a stored record (absolute, reversible, kept in `scene.geo_offset_m`); `measure` draws OpenStreetMap buildings into the image grid and finds the shift onto the strongest image edges (same method as `snap`), with a sharpness score and the before/after disagreement as confidence.
- Endpoints: `GET/PUT /api/assessments/{aid}/geo-offset`, `POST .../geo-offset/measure` (slow: Overpass).
- Map view: **Align** menu (arrows with 1, 5 or 20 m steps, Measure from OpenStreetMap, Apply, Reset).
- Not automatic: the offset differs per image, so a measured suggestion needs a look by eye; the Events view still places tile frames with the file's own georeference.

## A11 Governance foundation and first controls (2026-11-02)

Documents (`governance/`): intended use and excluded uses, risk register (15 risks), roles, control matrix (34 controls, status per control), decision log, datasheet (xBD), model cards (E14, E15), approved default model.

Software controls:
- **Approved default model** (`governance/approved_model.json`, `engines.approved_default`): the default model for area alerts and uploads is no longer the best test score; it is the approved one (pinned to E14 until the switch to E15 is decided and logged). `/api/models` flags it.
- **Audit log** (`api/audit.py`): append-only JSON lines with a hash chain (`runs/app/audit/audit.jsonl`); entries for assessments, reviews and retractions, map offset changes, exports, upload deletion. `GET /api/audit`, `GET /api/audit/verify`. The interface sends the reviewer name in the `X-Reviewer` header.
- **Reviews** (`api/reviews.py`): a reviewer name is required; a reason is required to dismiss or retract; every decision is kept in a history; a confirmed alert can be retracted (hidden from the map, exports and report like a dismissed one).
- **Provenance** (`api/provenance.py`): each new assessment stores SHA-256 of the input images and of the checkpoint, thresholds, software versions.
- **Gates** (`api/gates.py`): quality flags stored with the assessment and shown in the alert panel (before-image coverage, shift-only registration, unmeasured alignment, residual, coarse imagery, position as filed or adjusted, model not the approved default).
- **Exports and report**: GeoJSON and CSV carry a draft notice, the flags, the checkpoint hash and the position offset; the report's "Method and limits" lists traceability, flags, position status and the intended-use line.
- Assessments made before this change have no provenance; the report says so. Re-run them to record it.

Evaluation script: `scripts/eval_registration_effect.py` (E15c). Registration can run on a GPU for evaluation (`REGISTRATION_DEVICE`); the app stays on the CPU.
Tests: 42 pass (7 new in `tests/test_governance.py`, which also covers the approved default); the suite never writes to the real audit log (`tests/conftest.py`).

## A12 Calibration, evidence strength per alert, retention rule (2026-11-02)
- `src/calibrate.py`: temperature scaling of the damage head on validation pairs of the training pool, ECE before and after, coverage-risk table; writes `runs/<run>/calibration.json`. The engine applies the temperature only when the file says `"apply": true` (ECE lowered by at least 0.005). For E14 the temperature is 1.05 and the head is already well calibrated at pixel level (ECE 0.056), so it is not applied.
- Each area alert now carries `low_confidence_structures` and `low_confidence_share` (members below the review confidence); shown in the alert card ("weak evidence: check first" when at least half), in the GeoJSON and in the CSV.
- Upload retention rule and notice: `governance/retention.json`, `GET /api/policy`, notice in the upload dialog; with `upload_retention_days` set, expired uploads are deleted at start-up and logged to the audit log. Default: no automatic deletion.
- `scripts/measure_offset_study.py` (X8) runs the Align measurement on 3 tiles per event of the hold split.
- Tests: 9 in `tests/test_governance.py`; the full suite has 44 tests. `test_uploads.py::test_plain_pair_with_its_own_before_corners` failed once when the server was running three other jobs and passed alone; it waits on the background worker.

## A13 Multi-user access: accounts, units, roles, four-eyes confirmation (2026-11-02)
- Default model changed to E15 (`unet_paired_mis`) and the review threshold raised from 0.6 to 0.7 (decision log; E17 coverage-risk). The demo set and README numbers still come from E14 and are to be re-run.
- `api/auth.py`: users and an organisation tree of units (`runs/app/auth/`), scrypt password hashes, signed session tokens (cookie, or Bearer header for scripts), lock-out after 5 failed attempts, temporary passwords that must be changed, first administrator from `ENVIROSENSE_ADMIN_PASSWORD` or a generated password in `runs/app/auth/first_admin.txt`.
- Roles: administrator, analyst, approving officer, auditor. One permission rule per route (`auth.POLICY`); a route without a rule is refused, and a test enumerates the routes.
- Scope: uploads belong to the unit of the uploader; a user sees their unit and the units below, never siblings. Benchmark tiles are shared. Uploads made before accounts existed were adopted by the top unit.
- Review: an analyst *proposes*; a different approving officer *confirms*; only an officer retracts or exports. Reviewer identity now comes from the account; the typed name field is gone.
- Administration screens (users, units, approved model) and an audit view with chain verification; header shows who is signed in with unit and role.
- `scripts/seed_demo_accounts.py` creates a demonstration organisation (passwords in `runs/app/auth/demo_accounts.txt`).
- Tests: 53 pass (9 new in `tests/test_access.py`). Not security-tested: no TLS inside the app (the SSH tunnel carries it), no rate limit beyond the per-user lock-out, no penetration test.

## A14 PostgreSQL as the system of record (2026-11-03)
- Moved everything the app kept in JSON files to PostgreSQL 17 + PostGIS: accounts, units and sessions (`iam`), the audit log (`audit`), the review workflow with its history (`wf`), uploads and their jobs (`ingest`), assessments and alert outlines (`core`), and a semantic layer (`sem`). Schema as SQL migrations (Alembic, `db/migrations/`); the app runs as a role that cannot change the schema.
- Rules held by the database as well as by the code: a confirmation by the person who proposed is refused (`four_eyes`), a dismissal or retraction needs a reason, review history cannot be edited, the audit log refuses update, delete and truncate and requires each row to follow the last, units form a tree without cycles, there is always an active administrator, one approved model.
- Sessions are rows (signing out, a password change or deactivation ends them at once); sign-in lockout is stored per name and survives a restart.
- Uploads are processed by a job queue in the database: one job per upload, claimed with `FOR UPDATE SKIP LOCKED`, heartbeat, steps recorded, jobs of a dead worker queued again (3 attempts). `GET /api/jobs` shows them.
- Semantic layer: damage classes, versioned metric definitions, glossary, model versions with checkpoint hash, and thresholds with history. The review confidence threshold (0.7) is now read from `sem.thresholds` and changed by an administrator with a reason (`PUT /api/admin/thresholds/review_confidence`); this settles the open point that it was a code constant.
- Existing data imported with `scripts/db_import_files.py` (4 units, 10 users, 15 uploads, 66 assessments with 213 alerts, 6 audit entries; the hash chain verified after import). Backups: `scripts/db_backup.sh`, restore check `scripts/db_restore_check.sh`; see `docs/operations.md` for limits (backups on the same disk, no point-in-time recovery).
- Tests: 68 run against a real PostgreSQL (`envirosense_test`), built from the migrations each run. `tests/test_database.py` covers the database rules, the job queue, geometry and the semantic layer.

## A15 Roles, permissions and the route policy as data (2026-11-03)
- Migration 0003: `iam.roles`, `iam.permissions`, `iam.role_permissions`, `iam.permission_conflicts`, `iam.route_policy`; `iam.users.role` is a foreign key to `iam.roles`. The rules that were in `auth.PERMS` and `auth.POLICY` (13 permissions, 27 route rules) are now rows with the same effect.
- Authorization is by permission everywhere, not by role name: reviewing needs `review`, confirming or retracting needs `approve`, deleting any upload needs `delete_upload`, and the screens a user gets follow their permissions.
- An administrator of the top unit creates custom roles (optionally based on another) and changes their permissions with a reason; each change is in the audit log. Built-in roles are fixed by the database. Separation of duties is a table: no role may hold both account management or audit reading and the permissions that handle imagery, alerts or exports.
- Roles screen in the administration area (list, create, edit, delete, with the conflict shown before saving).
- Not done: per-unit roles (roles are organisation-wide), time-limited grants to a single user, a second administrator co-signing a role change, sign-in through an external identity provider.
- Tests: 75 pass; 7 new in `tests/test_database.py`.

## A16 Approval requests: co-signed changes (2026-11-03)
- Migration 0004: `wf.approval_policy` and `wf.approval_requests`. Changing the approved model, the review threshold or a custom role's permissions is now a request that a different eligible administrator approves; the change is made in the same transaction as the approval (`api/approvals.py`).
- The database holds the rules: decider is not the requester (unless nobody else is eligible, checked by a trigger), a decided request cannot be edited, a rejection needs a reason, one pending request per subject. Requests expire after 7 days. A request is dry-run when filed, so an impossible change is refused at once; one that stops applying fails and changes nothing.
- Approvals screen (pending with approve / reject / withdraw, and the decided history). The model and role screens say when a change is waiting for approval.
- With one administrator the change is made at once and recorded as self-approved. Not done: approving a request by more than one person, a request for exports, notification of approvers (they see requests when they open the screen).
- Tests: 82 pass (7 new in `tests/test_approvals.py`).

## A17 Interface redesign (2026-11-03)
- One design system for every screen (`web/src/styles.css`, `web/src/ui.tsx`): tokens (colour, type, radius, shadow), buttons, icon buttons, badges, avatars, cards, dialogs, notices, empty states, tables and form fields. Icons from lucide-react (pinned 0.468.0). Saturated colour is kept for damage data and for state.
- Administration is a console with a left navigation (Users, Units, Roles, Approvals, Approved model, Audit log; a count of requests waiting for the signed-in administrator), a top bar with the account menu, and one page per area: searchable users table with avatar, role and status badges and row actions; add and edit in dialogs; a temporary password is shown once with a copy button; the organisation as a tree; roles as cards with their permissions, the sensitive ones marked; approvals as cards with approve, reject (reason required) and withdraw; the approved model beside a change request; the audit log with action badges and a one-click chain check.
- Sign-in is a two-part page; the forced password change and the change-password dialog share the same form, with show/hide and a length hint.
- The analyst workspace keeps its map layout and now uses the same controls: review and severity as pills, buttons with icons, export as buttons, rename and delete as icon buttons, calmer detail panel.
- Checked in the browser as an administrator and as an analyst at 1440 x 900; at widths under 960 px the navigation collapses to icons and the sign-in brand panel is hidden. Not done: dark theme, a pass over the upload dialog and the event view beyond the shared controls, keyboard-shortcut help.

## A18 Alignment check before the assessment; one application frame for every role (2026-11-09)
- Uploads run in two jobs. The first reads the images, places the before image on the after image's grid by its coordinates, aligns it automatically
  (learned features, then phase correlation) and runs input checks (location, resolution, size, before image, capture order, overlap, colour difference).
  The upload then waits in the state "Check alignment"; the assessment job is queued only when a person confirms.
- The alignment check (`web/src/components/AlignView.tsx`): swipe, blink, overlay and side by side with linked zoom and pan; a grid; quality traffic light
  with method, matching features, residual and correction; the input checks; a choice of automatic, tie points, coordinates only or after image only.
  Tie points: pairs clicked in the before and after image give a similarity transform (least squares, exact for two pairs) with per-pair residuals.
  Confirming records who checked and when; the note goes into the assessment record and the audit log (`confirm_alignment`, `align_upload_manually`).
- API: `GET /api/uploads/{id}/alignment`, `GET .../preview/{which}`, `POST .../alignment/(manual|choose|confirm)` (migration 0005 adds the route rule).
  Uploads made through the API without `review_alignment` still run straight through, as before.
- Every role now uses one frame (`AppShell`): the dark navigation, top bar with crumbs and the account menu. Sections by permission: Assessments, Events and
  Model check for those who see imagery; Approvals, Approved model and Audit log; Users, Units and Roles for administrators. Assessments is a searchable
  table with status badges; one assessment opens with a header (back, name, hazard, status, rename, delete) and either the alignment check, progress, or the
  map with the alerts. The benchmark tiles moved to "Model check" with the mode and model choice in its own toolbar. The long explanation under the alerts
  is behind "How alerts are made and their limits".
- Tests: 84 pass (`test_alignment_is_checked_before_the_assessment`; a worker-test race fixed by patching before the job exists). Checked in the browser as
  an analyst at 1440 x 900 with an upload whose georeference was shifted by 12 px: the automatic alignment corrected it, tie points and confirm work, and
  the assessment completed with 5 alerts. Not checked: the administrator view in the new frame (a throwaway administrator account was not created).

## A19 Demo accounts at start-up (2026-11-11)
- `api/seed.py` writes the demo organisation and eight accounts (two administrators, three approving officers, two analysts, one auditor) at
  every start, all with the password `abc12345`, no forced change, and resets them if changed; it runs before the first-administrator bootstrap.
  On unless `ENVIROSENSE_DEMO_ACCOUNTS=0`. Changes are written to the audit log (`demo_accounts_seeded`).
- The sign-in page lists the demo accounts with their role and unit and signs in with one click (`GET /api/auth/demo-accounts`, public,
  migration 0006 adds the route rule; 404 when switched off).
- Tests: 2 new in `tests/test_seed.py`. Checked: every account signs in with the shared password and lands in its sections (analyst: the
  damage-assessment sections; administrator: governance and access, now in the same frame as everyone else).

## A20 Governance modules across the life cycle (2026-11-23)
- **Control register** (`governance/controls.json`, 56 controls in 13 stages) and **frameworks** (`governance/frameworks.json`: EU AI Act as benchmark,
  NIST AI RMF, ISO/IEC 42001 with 23894 and 42005, OECD, DAMA-DMBOK and OCHA, Pakistan). `api/compliance.py` checks every control's evidence now (tests,
  live checks, documents, dated records) and scores each framework; the technical file is generated from the same records. `control_matrix.md` is now
  generated (`app/scripts/control_matrix.py`).
- **Image intake:** source, licence and a rights confirmation are required; camera and device metadata are stripped from JPEG and PNG without
  re-encoding; an input-quality summary (blank or cloud, unusual image against the 1st to 99th percentile of 600 xBD training images,
  `governance/reference_image_stats.json`) joins the input checks. About 1 in 100 typical images is flagged (5 of 400 held-out training images).
- **Abstention:** a failed input check, or more than 60% of structures below the review confidence, makes the assessment abstain: no alerts, the
  would-be alerts kept as `withheld_alerts`, "Not assessed: needs a person" on the screen and in the report.
- **Versioned alert rule:** 250 m², 30 m and 50% are thresholds (with the abstention, quality, monitoring and review-behaviour values); thresholds
  are append-only (a database trigger refuses edits); every alert records the rule version.
- **Release gate:** the model registry scores every model against `acceptance_criteria.json`; approval with a closed gate needs a written exception,
  shown to the approver and kept in the decision log. Model cards are written by the training run (`src/model_card.py`); runs record the data-split hash.
- **Decision log, incidents, risks, access reviews** are tables in schema `gov` (decisions, incident events and access reviews cannot be changed;
  incidents cannot be deleted). Retracting an alert opens an incident. **Monitoring** (live precision from reviews, drift, abstention, review
  behaviour, audit chain) raises one incident per problem.
- **Reports** now need the export permission and are logged (before, any viewer could open them, unlogged). **Two-step sign-in** (TOTP) for any
  account; expected for administrators and officers.
- Screens: Compliance, Model registry (replaces Approved model), Thresholds, Monitoring, Incidents, Risk register, Data register, Decision log,
  Access review; evidence viewer, abstention banner and "report a problem" on alerts; source, licence and rights in the upload dialog.
- Migration 0007. Tests: 20 new (`tests/test_governance_modules.py`); the documentation test now checks the register. Workflows, decisions and flow
  diagrams per stage: `docs/governance_workflows.md`.

## A21 Agents over A2A, on the project's GPU server (2026-12-04)

**Agents**: three, each an A2A 1.0 server with a signed Agent Card:
- situation-report drafter;
- incident investigator;
- audit assistant, which delegates to the investigator over A2A.

**Tools**: agents reach data only through an MCP tool server. It enforces each agent's read-only allow-list and the requester's units, screens
untrusted text with a guard model, pseudonymises people and records every call.

**Checks and decisions**:
- the gateway checks every number in an answer against the tool server's records;
- a person accepts, edits or rejects every output;
- versions are approved by two administrators against criteria written in advance.

**Database**: migration 0008 (schema `agt`, approval kinds, thresholds, routes, risks R16–R20, scope decision) and 0009 (aggregated audit tools).

**Lessons from the first runs**:
- **Claims**: the model filled a claim's value with unrelated text, so claims became step id + field path only.
- **Citations**: it wrote sources into the sentences; the prompt and the retry message now forbid that.
- **Reasoning budget**: reasoning used the whole output budget, so effort is low with a no-reasoning retry.
- **Context**: an audit exceeded the 16k-token context, so aggregated tools and a context budget were added.

## A22 Any OpenAI-compatible language model; set-up for new users (2026-12-11)

- **Provider-neutral model settings** (`agents/common/config.py`, `llm.py`): `LLM_BASE_URL` and `LLM_API_KEY` replace the GPUStack-only names,
  which still work as a fallback. `LLM_FLAVOUR` picks the optional request fields: `vllm` (GPUStack, vLLM, SGLang: `reasoning_effort` and
  the Qwen thinking switch), `openai` (`max_completion_tokens`; `reasoning_effort` only with `LLM_REASONING=1`), or `basic` (standard fields only).
  The trace label comes from `LLM_PROVIDER`.
- **`.env.example`** lists every setting, with examples for OpenAI, vLLM, Ollama and OpenRouter. The README has a language-model section.
- **macOS**: `scripts/agents.sh` reads available memory with `vm_stat` when there is no `/proc/meminfo`, and the project's `scripts/bg.sh`
  falls back to `nohup` without `setsid`.

## A23 Models folder in the settings; app/.env read before anything else (2026-12-14)

- **`ENVIROSENSE_MODELS_DIR`** (`api/engines.py`, `api/service.py`): the folder holding one sub-folder per trained model. Default `runs/` in
  the project folder, as before; an absolute path or one relative to the project folder. A checkpoint outside the project is recorded with its
  full path in the provenance.
- **`app/.env` is loaded in `api/__init__.py`**, before any API module reads a setting. Until now it was loaded only when the agent modules were
  imported, so a setting read at import time (`APP_TORCH_THREADS`, the demo password) depended on import order.
- **README**: where the models go (folder tree, which program reads which path), every setting in `app/.env`; the models come from Google
  Drive through `scripts/get_models.sh` in the parent repository.

## A24 The app without the xBD dataset; a test database that recovers (2026-12-14)

- **No dataset, no error**: someone who has only the downloaded models has no `data/xbd`. `/api/scenes` failed with a server error, and because
  the page loaded the models and the benchmark tiles together, the model list stayed empty, so uploads had no model either. The scene catalogue
  is now empty without the dataset (`scenes.dataset_present()`), the response says `dataset: false`, the page loads the models on their own, and
  Model check and Events show a note instead of "Loading…". Checked in the browser with the final model only: a GeoTIFF demo pair was
  assessed by `unet_paired_mis` (143 structures; the system abstained because 71% were below the review confidence).
- **Tests**: the 18 tests that compare against xBD are skipped, with the reason, when the dataset is missing; a new test covers the app
  without it. The test database rebuilds itself when an interrupted run left it part-way through the migrations (only a database whose name
  ends in `_test`). Mac without xBD: 101 passed, 18 skipped.

## A25 Examples in the upload dialog; colour opacity on the damage map (2026-12-14)

- **Start from an example** (`api/examples.py`, `UploadDialog.tsx`, migration 0010): the dialog lists the example pairs in the examples folder
  (default `demo_set/`, `ENVIROSENSE_EXAMPLES_DIR`), fetches the chosen pair's images and `metadata.json`, and fills in the form. The upload
  is an ordinary one: same checks, rights confirmation and audit row. Only an example's own three files are served; the route needs the
  upload permission. Checked in the browser: Santa Rosa from the picker → alignment → 1 high alert, 5.0 ha.
- **No model found**: the dialog says so and how to fix it (`get_models.sh` or `ENVIROSENSE_MODELS_DIR`), instead of an empty model list.
- **Colour slider** in the map legend (`maskOpacity`, image and map views): fades the damage colours and the pixel damage map so the roofs
  underneath can be read; outlines stay.
- `demo_set/` metadata now carries the source and licence of the imagery (xBD, CC BY-NC-SA 4.0); its JPEG pairs and the two stress GeoTIFFs
  are in the parent repository.
- **Upload dialog redesigned** (same fields and checks): example picker as a highlighted card at the top; drop zones for the after and before
  images showing the chosen file and size, with a remove button; metadata.json as a link; sections Images, Details, Source and rights; the
  rights confirmation as one clickable card; the handling notice folded into "How uploaded images are handled"; the footer says what is
  still missing; the body scrolls, the header and buttons stay.
- **Location of a PNG/JPEG without typing four boxes** (`LocationPicker.tsx`): paste the four numbers in one field (any separators or
  brackets; a box written latitude first is swapped when that is certain, and a "Swap latitude and longitude" link covers the ambiguous case,
  e.g. Karachi at 24° N 67° E), or click two corners on an OpenStreetMap map; "Edit each corner" keeps the four fields. The line under it
  says where the box is, its size on the ground and the pixel size it implies (warning outside 0.2 to 1.2 m). The before image takes the
  after image's area unless "covers the same area" is unticked.
- **The location field reads what people paste** (`parseLocation`): four numbers; a GDAL geotransform (bare, or an xBD
  `xview_geotransforms.json` entry with its name and WKT), using the chosen image's real pixel size; a STAC item or any JSON `bbox`; GeoJSON
  (extent of all coordinates); our metadata.json corners; a whole xBD label file (affine fit of `features.xy` to `features.lng_lat`).
  Multi-line pastes are read before the input flattens them; the line under the field says what it read. Checked in the browser: the xBD
  geotransform entry for santa-rosa-wildfire_00000157 gives exactly the corners in demo_set/01.
- **Finding:** over 383 xBD hold tiles, the label files' pixel-to-lon/lat mapping is an exact affine (residual 0 m) with square pixels on the
  ground, while `xview_geotransforms.json` uses equal degrees per pixel in both axes; they differ in scale by 1 to 9 % (38 m median, 55 m at
  most at the far corner of a 1024 px tile). The geotransforms (and the demo_set corners made from them) are the approximate source;
  `geocal.py` corrects only a translation.
- **Incident panel:** long unbroken text (titles, descriptions, notes) wraps inside the panel instead of running out of it.
