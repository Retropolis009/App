# AI Video Automation Desktop Application

An Electron desktop application for AI-assisted editing workflows, with Adobe Premiere Pro as the sole editing engine target.

## Architecture

- Desktop: Electron, React, TypeScript, and Vite
- Backend: Python and FastAPI
- Editing engine target: Adobe Premiere Pro 25.6+ through a Premiere UXP panel
- Media tools: FFmpeg and FFprobe for metadata, thumbnails, extraction, scene detection, and silence analysis
- Audio intelligence: OpenAI file transcription with persisted segments, word timestamps, and local pause detection
- Visual intelligence: configurable OpenAI vision analysis of selected local keyframes with persisted scene descriptions and transcript correlation

The application has a persistent project media library, transcript and visual intelligence, editing plans, Premiere execution orchestration, and post-export quality review. Transcription requires `OPENAI_API_KEY`; without it, the backend reports the missing configuration and does not create transcript content.

## Editing plan configuration

The editing intelligence workspace reuses backend `OPENAI_API_KEY`; `OPENAI_EDITING_MODEL` optionally selects the model and defaults to `gpt-5.4-mini`. Plan generation requires at least one completed transcript or visual scene analysis in the selected source set. The backend retrieves structured records and sends those records to the provider, never full source videos. It validates source IDs, transcript/scene references, source bounds, contiguous timeline timing, target duration, overlays, and export settings. Plans and revisions persist in SQLite. Approval permits submission to the connected Premiere UXP executor; unsupported plan operations are blocked.

## Speech transcription configuration

Set `OPENAI_API_KEY` in the operating system user environment, then start or restart the desktop application. The Python backend reads the credential directly; the renderer receives only whether a key is configured. `OPENAI_TRANSCRIPTION_MODEL` is optional and defaults to `whisper-1` for word-level timestamps. OpenAI currently lists `whisper-1` and `gpt-4o-transcribe-diarize` as deprecated with shutdown scheduled for February 26, 2027. `gpt-4o-transcribe-diarize` can return segment-level speaker labels but not word timestamps; newer `gpt-transcribe` responses do not currently provide either format.

## Visual analysis configuration

Visual analysis uses the same backend-only `OPENAI_API_KEY`. `OPENAI_VISION_MODEL` is optional and defaults to `gpt-5.4-mini`. `VISUAL_FRAME_SAMPLE_EVERY` controls the scene stride (default `1`), and `VISUAL_MAX_FRAMES` caps frames per asset (default `80`). The pipeline uses existing FFmpeg keyframes and the media thumbnail; it sends individual JPEG frames to the vision API, not the original video. Each analyzed scene stores its time range, visual fields, frame timestamp, and overlapping transcript text when a completed transcript exists.

The backend has a generic editing-engine interface and a Premiere UXP adapter. The plugin implements documented handlers for media import, sequence creation, clip placement and Premiere export. It uses persistent SQLite commands and only records results received from Premiere. These handlers have not been run against a live Premiere installation in this environment; runtime API presence is not live verification.

## Export quality and delivery

After a confirmed Premiere export, the backend creates a persistent SQLite quality report linked to the execution job and plan revision. FFprobe reads output metadata, FFmpeg performs a full decode plus configurable black/frozen-frame, silence, peak-level and mean-level checks, and the backend records a SHA-256 digest. Set `QC_BLACK_MIN_SECONDS`, `QC_FREEZE_MIN_SECONDS`, `QC_SILENCE_DB`, `QC_SILENCE_MIN_SECONDS`, `QC_LOW_AUDIO_MEAN_DB`, and `QC_AV_DURATION_TOLERANCE_SECONDS` to adjust local detection thresholds. Detection findings are evidence for review and can include intentional black frames or pauses.

Optional AI review uses `OPENAI_API_KEY` and `OPENAI_QUALITY_MODEL` (defaulting to the editing model). It sends plan and execution evidence plus up to four selected exported frames, never the whole video by default. AI output is stored as recommendations and cannot approve an export. Human approval requires technical verification, and delivery is a local record tied to the unchanged file hash. Failed/interrupted checks can be resumed when the project reports are reopened. Premiere export and UXP execution still require live Adobe verification.

## Requirements

- Windows for current development; macOS is the planned production platform and still requires validation
- Node.js 20+
- Python 3.11+
- Premiere Pro 25.6 or later and UXP Developer Tool 2.2.1 for future UXP plugin development/testing

Adobe announced UXP support in Premiere 25.6 and documents UXP network operations with Premiere 25.6 and UXP Developer Tool 2.2+. Check the [Premiere UXP network guide](https://developer.adobe.com/premiere-pro/uxp/resources/recipes/network/) and [Premiere UXP manifest guide](https://developer.adobe.com/premiere-pro/uxp/plugins/concepts/manifest/). Plugin communication has not been tested because Premiere is not installed here.

## Install and run

```powershell
npm install
npm run backend:install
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
