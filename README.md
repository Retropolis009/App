# ThePodProduction Desktop Application

An Electron desktop application for AI-assisted editing workflows, with Adobe Premiere Pro as the sole editing engine target.

## Architecture

- Desktop: Electron, React, TypeScript, and Vite
- Backend: Python and FastAPI
- Editing engine target: Adobe Premiere Pro 2023+ through the installed CEP panel (`premiere-cep/`); the separate UXP adapter remains experimental
- Media tools: FFmpeg and FFprobe for metadata, thumbnails, extraction, scene detection, and silence analysis
- Audio intelligence: OpenAI file transcription with persisted segments, word timestamps, and local pause detection
- Visual intelligence: configurable OpenAI vision analysis of selected local keyframes with persisted scene descriptions and transcript correlation
- Sync proposals: offline FFmpeg scratch audio plus GCC-PHAT analysis, confidence/drift reporting, and saved per-project master offsets

The application has a persistent project media library, transcript and visual intelligence, editing plans, Premiere execution orchestration, and post-export quality review. Transcription requires `OPENAI_API_KEY`; without it, the backend reports the missing configuration and does not create transcript content.

## Editing plan configuration

The editing intelligence workspace reuses backend `OPENAI_API_KEY`; `OPENAI_EDITING_MODEL` optionally selects the model and defaults to `gpt-5.4-mini`. Plan generation requires at least one completed transcript or visual scene analysis in the selected source set. The backend retrieves structured records and sends those records to the provider, never full source videos. It validates source IDs, transcript/scene references, source bounds, contiguous timeline timing, target duration, overlays, and export settings. Plans and revisions persist in SQLite. Approval permits submission to the connected Premiere UXP executor; unsupported plan operations are blocked.

## Speech transcription configuration

Copy `.env.example` to `.env` and enter `OPENAI_API_KEY`, or set the key as a Windows user environment variable. Windows environment variables take precedence, and restarting the app reloads settings. The default transcription adapter is `whisper-1` because the current file API supports the app's required word timestamps. OpenAI schedules it, `gpt-4o-transcribe`, and `gpt-4o-mini-transcribe` to shut down February 26, 2027. Set `OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper` to use the optional local adapter (`pip install faster-whisper` in `.venv`); it returns the same normalized word/segment structure without API charges. `gpt-transcribe` is not a drop-in replacement for timestamped editing evidence.

## Visual analysis configuration

Visual analysis uses the same backend-only key and defaults to `gpt-5.4-mini` with `OPENAI_VISION_DETAIL=low`. Set detail to `high` for closer visual reads. `VISUAL_FRAME_SAMPLE_EVERY` controls scene stride (default `1`), and `VISUAL_MAX_FRAMES` caps frame requests per asset (default `80`). Existing frame descriptions are reused when asset/model/detail/frame timestamp/path match. Costs are recorded per project: transcription uses estimated minutes; vision and planning use response token usage and configurable default rates in `.env.example`. These are estimates; billing may differ by model snapshot, cached tokens, image accounting, retries, and rate changes.

The CEP panel communicates with FastAPI over HTTP at `127.0.0.1:8008` (heartbeat/command polling); CEP DevTools uses port `8088`. Its endpoints are `POST /editing-engine/plugin/heartbeat`, `GET /editing-engine/plugin/commands/next`, and `POST /editing-engine/commands/{id}/result`. On Windows run `powershell -ExecutionPolicy Bypass -File scripts/install-cep.ps1`, restart Premiere, open a project, and choose **Window → Extensions → ThePodProduction (CEP)**. Start the desktop app and click **Connect**. For plan execution, also authorize each source file in the CEP panel and link its active Premiere project from the desktop app. The panel installs under `%APPDATA%\Adobe\CEP\extensions\com.aivideoautomation.premiere.cep` as a junction to this repo. Sequence preset and export preset selection remain panel steps.

## Multi-camera and external audio sync

Import all cameras and the recorder file, then click **Analyze sync** in Step 1. Choose the clean master audio or use the deterministic auto-pick (prefers audio-only, then 48 kHz, then longest). The backend samples scratch audio at up to three points, estimates offsets with normalized FFT/GCC-PHAT correlation, reports confidence and drift, and flags non-48 kHz audio and likely VFR. Low-confidence files require manual review; manual overrides are saved per project. Sync analysis is offline.

For plan execution, a saved audio-only master is imported and placed on Premiere A1 for the plan duration. Video source in/out timestamps remain source-local and plan segments remain contiguous. The current CEP compiler still places selected picture clips on V1; it does not create stacked synchronized V1/V2 camera tracks or automatically compensate source camera clips for the measured per-camera offsets. Review multi-camera angles in Premiere and manually align/mute camera scratch audio where needed. VFR detection is a warning; automatic CFR transcoding is not performed. Therefore sync proposals and master audio placement are useful, but this is not a fully automated multicamera conform.

## Export quality and delivery

After a confirmed Premiere export, the backend creates a persistent SQLite quality report linked to the execution job and plan revision. FFprobe reads output metadata, FFmpeg performs a full decode plus configurable black/frozen-frame, silence, peak-level and mean-level checks, and the backend records a SHA-256 digest. Set `QC_BLACK_MIN_SECONDS`, `QC_FREEZE_MIN_SECONDS`, `QC_SILENCE_DB`, `QC_SILENCE_MIN_SECONDS`, `QC_LOW_AUDIO_MEAN_DB`, and `QC_AV_DURATION_TOLERANCE_SECONDS` to adjust local detection thresholds. Detection findings are evidence for review and can include intentional black frames or pauses.

Optional AI review uses `OPENAI_API_KEY` and `OPENAI_QUALITY_MODEL` (defaulting to the editing model). It sends plan and execution evidence plus up to four selected exported frames, never the whole video by default. AI output is stored as recommendations and cannot approve an export. Human approval requires technical verification, and delivery is a local record tied to the unchanged file hash. Failed/interrupted checks can be resumed when the project reports are reopened. Premiere export and UXP execution still require live Adobe verification.

## Requirements

- Windows for current development; macOS is the planned production platform and still requires validation
- Node.js 20+
- Python 3.11+
- Premiere Pro 2023 or later for the CEP panel (CSXS 11)

CEP must be allowed to load unsigned local extensions using the script above. Premiere is not installed in this environment, so runtime installation and live execution remain unverified.

## Install and run

```powershell
npm install
npm run backend:install
Copy-Item .env.example .env
npm run dev
```

`npm run backend:install` creates a project-local `.venv` and installs the backend requirements there. Electron prefers that same interpreter when it starts FastAPI. FFmpeg and FFprobe remain external runtime tools and must be on `PATH` or available in the supported Windows WinGet location.

Run the backend by itself:

```powershell
npm run backend:dev
```

## Checks

```powershell
npm run typecheck
npm run build
npm run backend:test
```

Focused backend checks cover persistent engine commands, dependency ordered operation results, quality report creation, and verification of a synthetic local FFmpeg export. TypeScript type checks pass. Real Premiere export, live UXP calls, and review against real customer edits remain unverified.

Run `.\.venv\Scripts\python.exe backend\scripts\health_check.py` for FFmpeg/FFprobe, a no-generation OpenAI key check, CEP status, and a synthetic known-offset sync accuracy check.
# Offline podcast rough cuts

Set `OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper` in the backend `.env` to use local word timestamps without `OPENAI_API_KEY`. Install it into the same Python environment used by the backend with `python -m pip install faster-whisper`. The speech model downloads on first use and is then cached locally. CPU uses the app defaults (`FASTER_WHISPER_DEVICE=cpu`, `FASTER_WHISPER_COMPUTE_TYPE=int8`). Python 3.14 support for native dependencies can vary by platform; use an environment with compatible wheels if the install fails.

In Step 2A, choose **Separate mic tracks · RMS** when each speaker has their own imported audio-only microphone recording. FFmpeg creates temporary 8 kHz mono copies, uses RMS activity on the synchronized master timeline, and tags words `SPEAKER_00`, `SPEAKER_01`, etc. Keep the master recording selected as the audio source. The scratch copies are removed after attribution.

**One mixed track · pyannote** is optional and lazy-loaded. It is not in `backend/requirements.txt` and is not imported unless selected. Install `pyannote.audio` into the backend environment, set `HF_TOKEN`, accept the selected Hugging Face model terms, and set `PYANNOTE_DIARIZATION_MODEL` if using a different model. Model weights download/cache on first use. If the optional package or model is unavailable, the UI job reports the reason and can be retried in multi-track mode.

For a two-camera local conform:

1. Import the external master audio plus both camera files and wait for Step 1 to finish.
2. In Local Multi-Camera Sync, choose the external recording as Master audio and click **Analyze sync**. Review low-confidence or drift warnings and save any manual offsets.
3. Step 2A is optional. If you have separate mic recordings, local faster-whisper can label them `SPEAKER_00`, `SPEAKER_01`; otherwise skip transcription and the rough-cut builder uses synced RMS windows or deterministic alternating speaker shots.
4. In Offline camera switch, assign camera 1 and camera 2 to `SPEAKER_00` and `SPEAKER_01`; optionally assign a third wide camera to WIDE. Click **Build & conform rough cut**.
5. In the Premiere CEP panel, connect to backend port 8008, select the Premiere project, authorize all source media, and choose a sequence preset with at least one video track per assigned camera plus one extra program track. The continuous synchronized camera layers use V1…Vn, switched program shots use V(n+1), and master-only audio is placed on A1. The execution job contains per-clip track, offset, and warning results.

The CEP panel uses the video tracks already present in the selected sequence preset. It reports a missing track as a failed placement rather than creating tracks silently. The program track overlays the synchronized camera layers; disable it in Premiere to inspect those aligned sources. This rough cut leaves pauses in place and does not resample clock drift; the sync warnings identify files that need manual review.
