# Implementation prompts V3 — Geoservice | Client-supplied map styles

Two implementation prompts (19–20) continuing promptlist-v2.md (prompts 11–18, completed). The authoritative requirements are in **AGENTS-v3.md**, read together with AGENTS.md and AGENTS-v2.md. Run one prompt at a time in the same repository and check the result before continuing.

## Before you start

- Work in the WSL checkout. Make sure it is clean and contains AGENTS-v3.md and this file.
- The live database holds real imported countries. This feature needs no import, migration or data change. Run the test suite on a disposable Compose project, never against the live database.
- No downloads of geographic data are needed.

## Prompt 19 — Accept a custom style with a map request

```text
Read AGENTS.md, AGENTS-v2.md, AGENTS-v3.md and the current map, style and upload code. Implement AGENTS-v3 §2–§4: an optional style_file upload on POST /maps/gpx. Keep the change small and reuse the existing loader, schema and renderer.

- Split the style loader so presets and uploads share one bytes-to-validated-Style function. Reserve the ID custom for uploads; PRESETS and the CLI stay limited to the four presets.
- Extend read_upload so /maps/gpx can opt in to a second, separately limited file. /geocode/track keeps its current behaviour.
- Require exactly one of style and style_file. Return the statuses and codes from the AGENTS-v3 §2 error table, with a one-line message that names the faulty field or line. Do not log style content or validation messages.
- Return 422 for contour intervals of an uploaded style that do not fit the installed base, and keep 503 for presets.
- Update the OpenAPI schema and descriptions. Set the application version to 0.5.0 everywhere it is declared and confirm that a 0.4.0 data pack still passes verification and restore checks.

Tests, using the existing synthetic fixtures and the real renderer:
- Each preset copied with id: custom validates. For at least one of them, the rendered PNG has the same pixels as the preset.
- A distinct custom style (different route colour and width, one layer hidden, different page size) renders as PNG, SVG and PDF. Check the actual output, not only the status, and check X-Map-Style and the filename.
- Request overrides take precedence over the uploaded page values.
- Every row of the error table, including both or neither style field, wrong id, missing section, unknown key, duplicate key, anchor or tag, excessive nesting, non-UTF-8 bytes, an empty file, an oversized file, and a style sent as a text field.
- A custom style without terrain layers renders when no DEM is installed; one with visible contours returns the documented 503.
- An invalid upload does not block the next render, and a style change in one request does not affect a following preset request.
- /geocode/track still rejects an additional file. Existing preset tests pass without weakening their assertions.

Acceptance: the full test suite passes on a disposable Compose project with zero skipped tests; /docs loads and shows both style options. Record decisions, commands and results in docs/implementation-status.md. Leave the remaining documentation for prompt 20. Summarize and stop.
```

## Prompt 20 — Documentation, API handoff guide and final check

```text
Read AGENTS-v3.md, docs/implementation-status.md and the implementation from prompt 19. Complete the documentation in AGENTS-v3 §5 and verify it against the running service. Fix defects you find, but add no features.

Correct geoservice_handoff_API_guide.md so an external project can use custom styles without access to this repository:
- Update the version to 0.5.0, the overview, the call selection table and the POST /maps/gpx field table. Replace the statement that requests cannot upload styles.
- Add a section "Send a custom style" explaining: choose style or style_file, never both; the file must be a complete version 1 style with id: custom; nothing is stored, so send it with every request; how page values and request overrides combine; which layers need installed terrain; where to read the installed contour base interval in GET /datasets.
- Include one complete, valid custom style YAML in the guide with short comments, so a client has a working starting point. Add a compact reference of all sections, allowed values, units and limits, including layer IDs and class keys, and the rule that all layers must be listed exactly once.
- Give a curl example and extend the Python client example with a style upload. Point out that style_file must be sent as a file part.
- Update the header, error, limits, privacy and client-test sections, including invalid_custom_style, style_limit and the two meanings of incompatible_contours. Explain which errors the client fixes and which need the operator.

Update docs/api.md, docs/map-styles.md, README.md and docs/architecture.md as described in AGENTS-v3 §5. Search all documentation and code comments for outdated statements such as "cannot upload styles", "only selectable IDs", "four presets" and "0.4.0", and correct those that describe current behaviour. Keep historical entries in docs/implementation-status.md and the older AGENTS and promptlist files unchanged.

Add a test that extracts the complete YAML example from the handoff guide and validates it with the real loader, so the guide cannot drift from the schema.

Final check:
- Run the full test suite on a disposable Compose project, then bash tests/acceptance/fixture.sh and python3 tests/portability.py.
- Rebuild and restart only the gis service of the normal installation; keep its database and data. Run bash tests/smoke.sh.
- Run the curl and Python examples from the guide against it with a non-private sample track inside an installed area. Render the guide's example style as PNG, SVG and PDF, inspect the results visually, and confirm that a preset request still works.
- Compare the OpenAPI output, docs/api.md and the guide for consistent field names, limits, statuses and codes.

Acceptance: every item in AGENTS-v3 §6 is met or explicitly reported as unverified with the reason. Record commands and results in docs/implementation-status.md. Summarize and stop.
```

## Completion checklist (not an additional prompt)

- [ ] The four presets behave as before.
- [ ] A client can send a complete custom YAML and receive PNG, SVG and PDF in that style.
- [ ] Invalid styles return a clear 4xx error and are never stored or logged.
- [ ] The handoff guide alone is enough to build and send a custom style.
- [ ] The guide's example YAML is checked by a test.
- [ ] The full test suite passes and the normal installation runs 0.5.0 with its data intact.
