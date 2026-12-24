# Editing Engine Architecture

## Layers

```text
Electron + React + TypeScript
             │ narrow preload IPC
             ▼
Python FastAPI application (SQLite persistence)
             │ EditingEngine interface
             ▼
PremiereUxpEngine adapter ── local HTTP contract ── Premiere CEP 11 panel (premiere-cep/)
                                                        └─ Premiere Pro 2023+ (ExtendScript ES3)
                                                 ── Premiere UXP panel (premiere-uxp/, isolated)
                                                        └─ Premiere Pro 25.6+
```

The AI pipeline depends on `EditingEngine` in `backend/app/engines/base.py`, not on Premiere objects. Both the active **CEP 11** panel (`premiere-cep/`) and the isolated **UXP** panel (`premiere-uxp/`) talk to the same backend contract.

## Backend / panel HTTP contract

The backend binds to `127.0.0.1:8008`. Commands, execution jobs, operations, project links, quality reports, and delivery history persist in SQLite (`backend/app/storage/database.py`).

| Method and path | Purpose |
| --- | --- |
| `GET /editing-engine/status` | Report connection status, active bridge (`premiere_cep` or `premiere_uxp`), host/plugin versions, project GUID, authorized media paths, and capabilities. |
| `POST /editing-engine/plugin/heartbeat` | Neutral heartbeat endpoint (used by `premiere-cep/` with `bridge_type: "premiere_cep"`). |
| `POST /editing-engine/uxp/heartbeat` | Legacy/UXP heartbeat alias (kept intact for `premiere-uxp/`). |
| `GET /editing-engine/plugin/commands/next` | Neutral command polling endpoint (used by `premiere-cep/`). |
| `GET /editing-engine/uxp/commands/next` | Legacy/UXP command polling alias (kept intact for `premiere-uxp/`). |
| `POST /editing-engine/commands` | Submit a capability-gated command directly (returns `503` if disconnected, `400` if capability missing). |
| `POST /editing-engine/commands/{id}/progress` | Report running command progress (`0..100`). |
| `POST /editing-engine/commands/{id}/result` | Post `{"success": true|false, "message": "…", "result": {...}}`. |
| `GET /editing-engine/commands/{id}` | Inspect command status and confirmed result. |
| `POST /editing-engine/plans/{revision_id}/execute` | Compile an approved plan and enqueue dependency-ordered execution operations. |
| `GET /editing-engine/projects/{project_id}/jobs` | List execution jobs and operation statuses for a project. |
| `POST /editing-engine/jobs/{job_id}/cancel` | Cancel queued (non-running) execution jobs safely. |
| `GET/POST /editing-engine/projects/{project_id}/premiere-link` | Link an app project to the active Premiere project GUID. |

Command statuses are `queued`, `running`, `succeeded`, and `failed`. On backend restart, interrupted `queued` operations are cancelled and in-flight `running` operations are marked `failed` without auto-requeueing so Premiere projects are never modified twice silently.

## Supported panel operations

Both `premiere-cep/` and `premiere-uxp/` implement capability-gated handlers for:

- `project_info`
- `sequence_list`
- `media_import`
- `sequence_create`
- `clip_place`
- `export` (`exportAsMediaDirect` in CEP; `EncoderManager.exportSequence` in UXP)

Additional plan operations emitted by `compiler.py` (`b_roll_place`, `transition`, `audio_adjust`, `text_overlay`, `captions`, `silence_removal`, `clip_rearrange`, `vertical_reframe`) are preflight-blocked until corresponding handlers are added.

## Networking and CORS

The API binds exclusively to loopback (`127.0.0.1:8008`) and enables CORS (`allow_origins=["*"]`) so Chromium-based CEP (`file://`) and isolated UXP (`uxp://plugin`) panel origins can send JSON requests and preflights. For future macOS UXP support, note that Adobe restricts `http://` in UXP on macOS (CEP does not have that restriction).
