# Editing Engine Architecture

## Layers

```text
Electron + React + TypeScript
             │ narrow preload IPC
             ▼
Python FastAPI application
             │ EditingEngine interface
             ▼
PremiereUxpEngine adapter ── local HTTP/HTTPS contract ── future UXP panel
                                                               │
                                                               ▼
                                                       Premiere Pro 25.6+
```

The AI pipeline should depend on `EditingEngine` in `backend/app/engines/base.py`, not on Premiere objects. `PremiereUxpEngine` isolates engine status and command handoff. A second engine can implement that interface without changing the desktop renderer or AI-facing service contract.

## Backend/UXP contract

The backend binds to `127.0.0.1:8008`. JSON endpoints:

| Method and path | Purpose |
| --- | --- |
| `GET /editing-engine/status` | Report whether a recent UXP heartbeat was received and report host/plugin versions. |
| `POST /editing-engine/uxp/heartbeat` | UXP panel sends `{"plugin_version":"…","host_version":"…"}`. |
| `POST /editing-engine/commands` | Application submits a high-level operation and local media paths. Returns a queued command or `503` if the UXP panel has not connected. |
| `GET /editing-engine/uxp/commands/next` | UXP panel polls for one queued command. |
| `POST /editing-engine/commands/{id}/result` | UXP panel returns `{"success":true|false,"message":"…"}`. |
| `GET /editing-engine/commands/{id}` | Application polls command status and result. |

The initial high-level operation name is `execute_test_edit`; its parameters are `media_paths` (array of local absolute paths), `start_seconds` (nonnegative number), and optional `end_seconds` (greater than the start). This is an application-to-plugin contract, not a claim about Adobe DOM method names. The UI does not submit it until the UXP plugin has been implemented and tested.

Command status values are `queued`, `running`, `succeeded`, and `failed`. These endpoints currently hold in-memory state; pending work is lost when FastAPI restarts. There is no UXP panel implementation in this repository yet.

## UXP networking constraints

Adobe documents UXP `fetch()` with a manifest network permission allow-list. UXP network calls also need backend CORS behavior that matches the origin Premiere sends; that origin and the request flow need validation inside Premiere before setting a restrictive allow-list. No broad CORS policy is enabled here. Adobe documents that Premiere on macOS restricts `http://` URLs, so the future macOS local bridge must use HTTPS or another supported transport verified in Premiere. This localhost HTTP contract is therefore prepared for Windows development only, not represented as cross-platform complete.

The future plugin must declare the supported Premiere host and minimum version in its UXP manifest, and should use only Premiere DOM calls confirmed in Adobe's API reference for that version. No Premiere API calls or plugin entry points have been added in this migration.
