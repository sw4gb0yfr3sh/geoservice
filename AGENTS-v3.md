# AGENTS-v3.md — Geoservice V3 | Client-supplied map styles

## 0. How this file relates to AGENTS.md and AGENTS-v2.md

AGENTS.md (V1) and AGENTS-v2.md (V2) are implemented and stay unchanged as history. Read all three before any work. This file overrides them only where stated here; everything else keeps its meaning. Execute promptlist-v3.md one prompt at a time, in order.

V3 overrides these V1 statements:
- "Select style file only from trusted configured styles directory by ID" (AGENTS.md §6) becomes: select one of the four presets by ID, **or** use one complete style YAML uploaded with the request.
- "Maintain … not an unrestricted design API" stays true. An uploaded style can only use the existing version 1 style schema and its limits.

## 1. Mission and scope

An external project can send its own style YAML together with a GPX to `POST /maps/gpx` and receive a map drawn in that style. The four presets keep working exactly as before.

### Included
- An optional style file upload on the existing `POST /maps/gpx`.
- The same strict validation as for presets, with errors a client developer can act on.
- Tests, complete documentation, and a corrected `geoservice_handoff_API_guide.md`.

### Excluded
- New routes, stored or named client styles, a style registry, style listing or style download over HTTP.
- Partial styles, or merging an upload with a preset. An upload is always a complete style.
- New style keys, layers, fonts or feature classes; schema version stays 1.
- Style YAML as an inline text field, a JSON style format, a URL or a file path.
- New CLI commands, database migrations, new dependencies, or changes to packs, imports or the launcher.
- Fixed map scale, explicit bounding box or named paper sizes.

This is a small change. Extend the existing functions; do not add a second loader, schema or render path.

## 2. API contract

`POST /maps/gpx` stays multipart/form-data.

| Part | Rule |
| --- | --- |
| `gpx` | Required file, unchanged. |
| `style` | Text field, one of `minimalist`, `topographic`, `street`, `monochrome`. No longer always required. |
| `style_file` | New optional **file** part: one UTF-8 style YAML, at most 64 KiB. |
| All other fields | Unchanged. |

- Send **exactly one** of `style` and `style_file`. Both or neither returns 422 `invalid_map_options` with a message naming the two fields.
- The upload must be a complete version 1 style with `id: custom`. The ID `custom` is reserved for uploads. `style=custom` is not a valid preset choice, and a `custom.yaml` in the styles directory is never selectable.
- Ignore the uploaded filename and its declared content type. Never log, echo or store the filename.
- `width_px`, `height_px`, `dpi` and `padding_m` override the values in the uploaded `page` exactly as they do for a preset, and the combined page is validated again.
- Success headers keep their meaning. For an upload, `X-Map-Style` is `custom` and the download filename is `route-custom.<format>`.
- Requests using a preset keep their current behaviour, statuses, headers and output.

### Errors

Use the existing `code` + `message` envelope.

| Case | Status and code |
| --- | --- |
| Uploaded style is malformed, incomplete, not UTF-8, has an unknown key or a bad value, or its `id` is not `custom` | 422 `invalid_custom_style`. The message names the field or line and the reason. |
| Uploaded style exceeds 64 KiB | 413 `style_limit` |
| `style_file` sent as plain text instead of a file, or sent twice | 422 `invalid_multipart` |
| Visible contour interval does not fit the installed base interval | Upload: 422 `incompatible_contours`. Preset: stays 503. |
| Uploaded style is valid, but the page after request overrides is not | 422 `invalid_map_options` (existing) |
| Uploaded style shows contours or hillshade that are not installed | 503 `dem_unavailable`, `contours_unavailable` or `hillshade_unavailable` (existing) |
| An installed preset is broken | 503 `invalid_style` (existing; the operator must repair it) |

Terrain requirements of an upload depend only on its visible layers. The rule that `topographic` always needs a DEM applies to that preset only.

## 3. Implementation guidance

Verify these observations against the current code first:

- `maps/styles.py` `load_style` combines safe file opening with parsing and validation. Split it so that presets and uploads share **one** function that turns bytes into a validated `Style`. Keep the regular-file, no-symlink and preset ID checks for presets.
- `maps/schema.py`: `Style.id` must accept `custom`; `PRESETS` and the CLI choices remain the four presets.
- `api/uploads.py` `read_upload` allows one file and is shared with `/geocode/track`. Let the caller opt in to the second file and its size. `/geocode/track` must keep rejecting any extra file.
- Raise the bounded request size for `/maps/gpx` by the style limit only. Check the size of each file separately, so a large style cannot use up the GPX allowance or the reverse. Close all uploads on every path.
- `maps/worker.py` already receives the validated style as JSON and validates it again. No raw YAML goes to the worker or to disk.
- Update the OpenAPI request schema: `style_file` as binary, `style` optional, and the exactly-one rule expressed in the schema and in the field descriptions. `/docs` must still be able to send both kinds of request.

## 4. Security and privacy

- An uploaded style is untrusted input. All existing protections apply: safe loading; no tags, anchors, aliases or duplicate keys; bounded size, depth and event count; unknown keys rejected; only listed fonts and feature classes; no paths, URLs, SQL or expressions.
- Mandatory attribution cannot be hidden or made illegible by an upload.
- Validation errors go to the requesting client only. Limit the message to one line of at most 300 characters. Never write style content or these messages to the logs.
- Styles are held only for the request, like the GPX. Existing pixel, feature, time and concurrency limits still apply.

## 5. Documentation

Documentation is part of the feature. Someone working on an external project, without access to this checkout, must be able to use it from the handoff guide alone. Remove or correct every statement that a request cannot supply a style.

- **`geoservice_handoff_API_guide.md`**: see prompt 20 for the required content.
- **`docs/api.md`**: request fields, a curl and a Python example with an upload, headers, limits and errors.
- **`docs/map-styles.md`**: separate "edit a preset on the server" (operator, affects all clients) from "send a custom style" (client, affects one request). Correct the statements about selectable IDs and about what a map request cannot supply.
- **`README.md`**: a short mention with links. **`docs/architecture.md`**: only where it describes style loading or request handling.
- **`docs/implementation-status.md`**: decisions, exact test commands and results, anything unverified.

The application version becomes **0.5.0** in every place that declares it. Data packs written by 0.4.0 must remain restorable.

## 6. Definition of done

- A copy of any preset with only `id` changed to `custom` renders the same map as that preset.
- A clearly different custom style produces a visibly different PNG, SVG and PDF through the real API and renderer.
- Every error in §2 is covered by a test, and preset requests behave as before.
- `/geocode/track` and the other routes are unchanged.
- The full existing test suite passes with nothing skipped.
- The examples in the handoff guide have been run against the real service.
