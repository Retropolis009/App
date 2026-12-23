# AI Video Automation Bridge for Premiere Pro

This is a development UXP panel for Premiere Pro 25.6 or newer. It is the Adobe execution side of the AI plan workflow; the desktop application remains responsible for plan generation, approval, and orchestration.

## Install for development

1. Install Adobe UXP Developer Tool (UDT 2.2 or newer) from Adobe Creative Cloud.
2. Start the desktop application so its FastAPI backend listens on `127.0.0.1:8008`.
3. In UDT, choose **Add Plugin**, select this folder's `manifest.json`, then load the plugin into Premiere Pro 25.6 or newer.
4. Open the **AI Video Automation** panel from Premiere's plugin/panel menu.
5. Leave the backend field at `http://127.0.0.1:8008` and choose **Connect**. A project must be open.

The panel can refresh project/sequence information, select local media using the UXP file picker and import it into the active project's root bin, and handle capability-gated backend commands. For later plan execution, selected files receive UXP persistent tokens and do not need to be selected again unless the file moves or access is revoked. Choose a `.sqpreset`, an `.epr` export preset, and a new output file in the panel before those capabilities are advertised. The plugin never opens, overwrites, or edits an existing sequence automatically. Sequence creation uses a unique new sequence name.

## Permissions and connection

The manifest grants network access only to `http://127.0.0.1:8008` and requests file access through UXP's user-selected file picker. The panel rejects non-local backend URLs. It does not use shell access or execute JavaScript from commands.

The panel sends a five-second heartbeat with plugin ID, per-install instance ID, plugin version, Premiere version, active Premiere project GUID, and runtime API-presence capabilities. It polls the SQLite-backed command queue and posts structured results. Approved plans are preflighted; unsupported operation graphs are blocked before editing. Supported operations dispatch one at a time in dependency order. Import uses the authorized source token, sequence creation uses the chosen sequence preset, and clip placement uses `SequenceEditor.createInsertProjectItemAction` plus source in/out actions inside `Project.lockedAccess()` and `Project.executeTransaction()`. Export uses `EncoderManager.exportSequence` with the chosen export preset and waits for a render completion event and non-empty output confirmation. A command already recorded as running by this plugin instance is not blindly repeated after restart.

## Capability status

Handlers use documented Premiere UXP APIs for active project lookup, sequence enumeration and track counts, media import, sequence creation, source trimming/placement, and sequence export. Caption rendering, text overlays, transitions, audio processing, silence removal, vertical reframing, and angle switching remain unsupported and block a full plan before any operation runs. Export uses user-selected presets; the plugin does not yet verify that the selected sequence/export presets match all dimensions, frame-rate, or codec values requested by the plan. Export progress is reported at operation level while Premiere runs; the documented event description does not define a stable numeric payload for percent reporting. These handlers have not been run against a live Premiere installation in this environment. Runtime API presence is reported separately from live verification; no capability is live verified here.

## Adobe references used

- [Premiere UXP manifest](https://developer.adobe.com/premiere/uxp/plugins/concepts/manifest/)
- [Premiere Project API (25.6)](https://developer.adobe.com/premiere/uxp/ppro-reference/classes/project)
- [Premiere Sequence API (25.6)](https://developer.adobe.com/premiere/uxp/ppro-reference/classes/sequence)
- [Premiere SequenceEditor API (25.6)](https://developer.adobe.com/premiere/uxp/ppro-reference/classes/sequenceeditor)
- [Premiere EncoderManager API (25.6)](https://developer.adobe.com/premiere/uxp/ppro-reference/classes/encodermanager)
- [UXP filesystem operations and permission levels](https://developer.adobe.com/premiere/uxp/resources/recipes/filesystem-operations/)
- [UXP local file picker API](https://developer.adobe.com/premiere/uxp/uxp-api/reference-js/modules/uxp/persistent-file-storage/file-system-provider)
