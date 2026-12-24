# AI Video Automation Bridge — Premiere Pro CEP (CSXS 11)

Development CEP extension targeting **Adobe Premiere Pro 2023 (23.x)** and newer (`[23.0,99.9]`).

The legacy/future UXP plugin in `premiere-uxp/` is kept completely untouched and isolated for Premiere Pro 25.6+. This CEP panel targets the **existing local FastAPI HTTP contract** (`http://127.0.0.1:8008`) so it works immediately with no backend changes required.

## Files

- `CSXS/manifest.xml` — CEP 11 manifest (`PPRO [23.0,99.9]`, `--enable-nodejs`, `--mixed-context`)
- `.debug` — Chrome DevTools remote debugging port (`8088`) for inspecting the panel
- `index.html`, `panel.css`, `main.js` — Panel UI, heartbeat loop, command polling, and local file checks
- `lib/CSInterface.js` — Minimal CSInterface wrapper (`evalScript`, host environment, system paths)
- `jsx/host.jsx` — ES3-compatible ExtendScript host with strict JSON parsing/serialization

## Local setup (Windows, Premiere Pro 2023)

1. From the repository root, run the installer (enables CSXS 11 unsigned extensions and creates a junction):

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts/install-cep.ps1
   ```

2. Restart **Adobe Premiere Pro 2023**, open a project, then open **Window → Extensions → ThePodProduction (CEP)**.
3. Start the desktop app and click **Connect** in the panel. The panel's backend URL should be `http://127.0.0.1:8008`.
4. Select your local media via **Select and import media into active project**, pick a `.sqpreset` for sequence creation, and pick an `.epr` preset + new output file for export.

## Remote debugging

With Premiere Pro running and the panel open, visit `http://127.0.0.1:8088` in Chrome/Edge (configured in `.debug`).

## Implemented handlers

- `project_info` — reads `app.project.documentID`, `name`, `path`
- `sequence_list` — lists `app.project.sequences` with track counts
- `media_import` — imports authorized files into `rootItem` (reuses existing matches by normalized path)
- `sequence_create` — calls `createNewSequenceFromPreset` with duplicate-name guard and returns the new `sequenceID`
- `clip_place` — clears prior source in/out points, sets `sourceIn`/`sourceOut` (`mediaType = 4`), calls `insertClip`, and confirms the clip exists at the target timeline time
- `export` — calls `sequence.exportAsMediaDirect(outputPath, presetPath, ENCODE_ENTIRE)` after checking the output file is not already non-empty, then verifies the rendered file exists and has `length > 0`

## Tradeoffs & notes

- **`exportAsMediaDirect`** renders synchronously inside Premiere (simpler and deterministic for v1; Premiere's UI will block while rendering). Switch to `app.encoder.encodeSequence(...)` later if you want async rendering via Adobe Media Encoder.
- **No auto-retry on uncertain commands:** matching `premiere-uxp/`, any command or segment recorded as `running` across a reload is not repeated automatically.
- **Backend compatibility:** posts to the neutral `/editing-engine/plugin/heartbeat` (with `bridge_type: "premiere_cep"`) and `/editing-engine/plugin/commands/next` routes. The `/editing-engine/uxp/...` aliases remain intact for the isolated `premiere-uxp/` plugin.
- **Not yet live-tested in Premiere:** verify each operation manually against Premiere Pro 2023 (`23.2.0`) before relying on unattended runs.
