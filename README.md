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

The application has a persistent project media library, transcript and visual intelligence, editing plans, Premiere execution orchestration, and post-export quality review. Transcription can run locally with faster-whisper and does not require an API key. OpenAI transcription is an optional provider.

## Editing plan configuration

The editing intelligence workspace reuses backend `OPENAI_API_KEY`; `OPENAI_EDITING_MODEL` optionally selects the model and defaults to `gpt-5.4-mini`. Plan generation requires at least one completed transcript or visual scene analysis in the selected source set. The backend retrieves structured records and sends those records to the provider, never full source videos. It validates source IDs, transcript/scene references, source bounds, contiguous timeline timing, target duration, overlays, and export settings. Plans and revisions persist in SQLite. Approval permits submission to the connected Premiere UXP executor; unsupported plan operations are blocked.

## Speech transcription configuration

Copy `.env.example` to `.env` and enter `OPENAI_API_KEY`, or set the key as a Windows user environment variable. Windows environment variables take precedence, and restarting the app reloads settings. The recommended setup is `OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper`, `FASTER_WHISPER_MODEL=large-v3-turbo`, `FASTER_WHISPER_DEVICE=auto`, `FASTER_WHISPER_COMPUTE_TYPE=int8`, and `TRANSCRIPTION_LANGUAGE=ur`. Install the local adapter with `python -m pip install faster-whisper` in the backend environment. If CUDA initialization fails, the adapter retries on CPU with int8. OpenAI is an optional provider; `whisper-1` returns word and segment timestamps, while newer text-only models are represented as one whole-file segment.

## Local Auto-Render Reel MP4

Step 4 can render an approved plan without an OpenAI key or Premiere connection. Stage 1 assembles an H.264/AAC base MP4 with FFmpeg, crop-to-fill sizing, optional punch-ins, music duck/overlay, loudness processing, LUT, and SFX. Stage 2 uses the optional `remotion-reels/` package for English animated captions, brand theme, hook banner, logo, progress bar, and optional waveform. If Remotion is not installed or cannot render, the app returns the FFmpeg base MP4 and a warning.

To enable Stage 2 once, run `npm install` from `remotion-reels/`. Its Remotion packages are pinned to the same version. English captions use an English transcript or Faster-Whisper **Translate speech to English** output; Urdu originals remain available for transcript and speaker work. The project export is saved under app data at `projects/<project-id>/exports/`.

For a quick offline check, choose an approved plan for imported local clips and click **Auto-Render Reel MP4** in Step 4. Set Caption Style to **Off** for the simplest test. FFmpeg and FFprobe must be available through the app's existing tool configuration. Remotion licensing depends on who uses it; review the [Remotion license requirements](https://www.remotion.dev/docs/license) for your use case.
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

Use `OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper` in `.env` for local word timestamps without `OPENAI_API_KEY`. Install it into the backend environment with `python -m pip install faster-whisper`. The `large-v3-turbo` model downloads on first use and is cached. Defaults are `FASTER_WHISPER_DEVICE=auto` and `FASTER_WHISPER_COMPUTE_TYPE=int8`; CUDA startup errors fall back to CPU int8. Set `TRANSCRIPTION_LANGUAGE=ur` for Urdu and Urdu-English audio. In Step 2A, choose **Keep spoken language** for `task=transcribe`, or **Translate speech to English** for `task=translate`; both retain word timestamps. Set `TRANSCRIPTION_LANGUAGE=en` when transcribing English directly.

In Step 2A, use the default **Single mixed master** mode for one recording containing multiple speakers. Choose **Separate mic tracks · RMS** only when each speaker has a separate audio-only microphone recording. FFmpeg creates temporary 8 kHz mono copies and uses RMS activity on the synchronized master timeline; the scratch copies are removed after attribution.

**Single mixed master diarization** is the default and works with 2, 3, or more speakers. It uses optional `pyannote.audio`; install it with `python -m pip install pyannote.audio`, set `HF_TOKEN` in `.env`, and accept the Hugging Face model terms. The model downloads/caches on first use and uses CUDA when available, with CPU fallback. If the package or token is missing, transcription still completes without speaker labels and rough cuts use the Wide camera.

For a two-camera local conform:

1. Import the external master audio plus both camera files and wait for Step 1 to finish.
2. In Local Multi-Camera Sync, choose the external recording as Master audio and click **Analyze sync**. Review low-confidence or drift warnings and save any manual offsets.
3. Step 2A can transcribe the single mixed master and diarize any detected speakers with pyannote. If you have separate isolated mic recordings, select the secondary RMS mode instead. Without pyannote setup, the app still transcribes and safely cuts to Wide.
4. In Offline camera switch, assign camera 1 and camera 2 to `SPEAKER_00` and `SPEAKER_01`; optionally assign a third wide camera to WIDE. Click **Build & conform rough cut**.
5. In the Premiere CEP panel, connect to backend port 8008, select the Premiere project, authorize all source media, and choose a sequence preset with at least one video track per assigned camera plus one extra program track. The continuous synchronized camera layers use V1…Vn, switched program shots use V(n+1), and master-only audio is placed on A1. The execution job contains per-clip track, offset, and warning results.

The CEP panel uses the video tracks already present in the selected sequence preset. It reports a missing track as a failed placement rather than creating tracks silently. The program track overlays the synchronized camera layers; disable it in Premiere to inspect those aligned sources. This rough cut leaves pauses in place and does not resample clock drift; the sync warnings identify files that need manual review.
