const PLUGIN_ID = "com.aivideoautomation.premiere";
const PLUGIN_VERSION = "0.1.0";
const INSTANCE_ID = loadInstanceId();
const premiere = require("premierepro");
const { localFileSystem } = require("uxp").storage;
const seen = loadSeenCommands();
const errors = [];
let authorizedPaths = loadJson("aivideo.authorizedPaths", {});
let pendingResults = loadJson("aivideo.pendingResults", {});
let backend = "http://127.0.0.1:8008";
let connected = false;
let timers = [];
let currentCommand = null;
let capabilities = [];

const el = (id) => document.getElementById(id);
function loadInstanceId() {
  const key = "aivideo.instance";
  let id = localStorage.getItem(key);
  if (!id) { id = `${Date.now()}-${Math.random().toString(36).slice(2)}`; localStorage.setItem(key, id); }
  return id;
}
function loadSeenCommands() { try { return JSON.parse(localStorage.getItem("aivideo.commands") || "{}"); } catch { return {}; } }
function loadJson(key, fallback) { try { return JSON.parse(localStorage.getItem(key) || "null") || fallback; } catch { return fallback; } }
function normalizePath(value) { return String(value).replace(/\\/g, "/").toLocaleLowerCase(); }
async function rememberAuthorizedEntry(file) {
  const token = await localFileSystem.createPersistentToken(file);
  authorizedPaths[normalizePath(file.nativePath)] = token;
  localStorage.setItem("aivideo.authorizedPaths", JSON.stringify(authorizedPaths));
}
async function resolvePersistentEntry(key) {
  try {
    const token = localStorage.getItem(key);
    return token ? await localFileSystem.getEntryForPersistentToken(token) : null;
  } catch { return null; }
}
async function findProjectItemsByPath(folder, sourcePath, output = []) {
  if (!folder || typeof folder.getItems !== "function") return output;
  const items = await folder.getItems();
  for (const item of items || []) {
    if (typeof item.getItems === "function") await findProjectItemsByPath(item, sourcePath, output);
    else {
      try {
        const clip = premiere.ClipProjectItem.cast(item);
        if (normalizePath(await clip.getMediaFilePath()) === normalizePath(sourcePath)) output.push(item);
      } catch { /* bin, offline, or unsupported project item */ }
    }
  }
  return output;
}
function rememberCommand(id, status) {
  seen[id] = status;
  const keys = Object.keys(seen);
  while (keys.length > 200) delete seen[keys.shift()];
  localStorage.setItem("aivideo.commands", JSON.stringify(seen));
}
function persistPendingResults() { localStorage.setItem("aivideo.pendingResults", JSON.stringify(pendingResults)); }
async function queueCommandResult(id, payload, status) {
  pendingResults[id] = { payload, status };
  persistPendingResults();
  await flushPendingResults();
}
async function flushPendingResults() {
  for (const [id, pending] of Object.entries(pendingResults)) {
    try {
      await request(`/editing-engine/commands/${encodeURIComponent(id)}/result`, "POST", pending.payload);
    } catch (postError) {
      const saved = await request(`/editing-engine/commands/${encodeURIComponent(id)}`).catch(() => { throw postError; });
      if (!["succeeded", "failed"].includes(saved?.status)) throw postError;
      logError(`Command ${id} already has terminal backend status '${saved.status}'; retained Premiere result cannot replace it.`);
      delete pendingResults[id];
      persistPendingResults();
      rememberCommand(id, saved.status === "succeeded" ? "completed" : "uncertain");
      continue;
    }
    delete pendingResults[id];
    persistPendingResults();
    rememberCommand(id, pending.status);
  }
}
function safeBackend(value) {
  const url = new URL(value);
  if (url.protocol !== "http:" || !["127.0.0.1", "localhost"].includes(url.hostname) || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
    throw new Error("Backend must be a local HTTP address such as http://127.0.0.1:8008.");
  }
  return url.origin;
}
async function request(path, method = "GET", body) {
  const response = await fetch(`${backend}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`${method} ${path}: HTTP ${response.status} ${(await response.text()).slice(0, 300)}`);
  return response.status === 204 ? null : response.json();
}
function logError(error) {
  const message = `${new Date().toLocaleTimeString()} · ${error instanceof Error ? error.message : String(error)}`;
  errors.unshift(message); errors.splice(5);
  el("errors").replaceChildren(...errors.map(text => { const li = document.createElement("li"); li.textContent = text; return li; }));
}
async function inspectPremiere() {
  const result = { project: null, sequences: [], capabilities: [], hostVersion: "unknown", verified: [] };
  try { result.hostVersion = require("uxp").host.version; } catch { /* unavailable in older UXP hosts */ }
  const Project = premiere.Project;
  if (!Project) throw new Error("Premiere Project API is unavailable.");
  const project = await Project.getActiveProject();
  if (!project) throw new Error("Open a Premiere project to connect the execution bridge.");
  result.project = { id: String(project.guid), name: project.name, path: project.path };
  result.capabilities.push("project_info");
  if (typeof project.getSequences === "function") {
    const sequences = await project.getSequences();
    result.sequences = await Promise.all((sequences || []).map(async sequence => ({
      id: String(sequence.guid), name: sequence.name,
      videoTracks: typeof sequence.getVideoTrackCount === "function" ? await sequence.getVideoTrackCount() : null,
      audioTracks: typeof sequence.getAudioTrackCount === "function" ? await sequence.getAudioTrackCount() : null,
    })));
    result.capabilities.push("sequence_list");
  }
  if (typeof project.importFiles === "function" && typeof project.getRootItem === "function") result.capabilities.push("media_import");
  const sequencePreset = await resolvePersistentEntry("aivideo.sequencePreset");
  const exportPreset = await resolvePersistentEntry("aivideo.exportPreset");
  const exportFile = await resolvePersistentEntry("aivideo.exportFile");
  if (typeof project.createSequence === "function" && sequencePreset?.isFile) result.capabilities.push("sequence_create");
  if (typeof premiere.SequenceEditor?.getEditor === "function" && typeof premiere.TickTime?.createWithSeconds === "function") result.capabilities.push("clip_place");
  if (typeof premiere.EncoderManager?.getManager === "function" && typeof premiere.EventManager?.addEventListener === "function" && premiere.EncoderManager.EVENT_RENDER_COMPLETE && premiere.EncoderManager.EVENT_RENDER_ERROR && exportFile?.isFile && exportPreset?.isFile) result.capabilities.push("export");
  return result;
}
async function heartbeatAndRender() {
  const state = await inspectPremiere();
  const authorizedMediaPaths = [];
  for (const [normalizedPath, token] of Object.entries(authorizedPaths)) {
    try {
      const entry = await localFileSystem.getEntryForPersistentToken(token);
      if (entry && normalizePath(entry.nativePath) === normalizedPath) authorizedMediaPaths.push(entry.nativePath);
    } catch { /* expired authorization is excluded from execution preflight */ }
  }
  capabilities = state.capabilities;
  el("project").textContent = `${state.project.name} · ${state.project.path || state.project.id}`;
  el("sequences").replaceChildren(...state.sequences.map(sequence => {
    const li = document.createElement("li");
    li.textContent = `${sequence.name} · V${sequence.videoTracks ?? "?"}/A${sequence.audioTracks ?? "?"}`;
    return li;
  }));
  if (!state.sequences.length) { const li = document.createElement("li"); li.textContent = "No sequences"; el("sequences").replaceChildren(li); }
  el("capabilities").replaceChildren(...[
    ...state.capabilities.map(item => `${item} · implemented, runtime API present; not live verified`),
  ].map(item => { const li = document.createElement("li"); li.textContent = item; return li; }));
  await request("/editing-engine/uxp/heartbeat", "POST", {
    plugin_id: PLUGIN_ID, instance_id: INSTANCE_ID, plugin_version: PLUGIN_VERSION,
    host_version: state.hostVersion, capabilities, project_guid: state.project.id, project_name: state.project.name,
    authorized_media_paths: authorizedMediaPaths,
  });
  await flushPendingResults();
  el("badge").textContent = "Connected";
  el("badge").classList.add("connected");
  connected = true;
}
async function executeCommand(command) {
  if (!command || !command.id || typeof command.operation !== "string") return;
  if (pendingResults[command.id]) { await flushPendingResults(); return; }
  if (seen[command.id]) {
    if (seen[command.id] === "running") {
      await queueCommandResult(command.id, { success: false, message: "Previous plugin session recorded this command as running; outcome is uncertain, so it was not repeated." }, "uncertain");
    }
    return;
  }
  rememberCommand(command.id, "running");
  currentCommand = command.id;
  el("job").textContent = command.execution_job_id ? `Job ${command.execution_job_id}` : `Command ${command.id}`;
  el("operation").textContent = command.operation;
  let payload;
  let resultStatus = "completed";
  try {
    const result = await handlers[command.operation](command.parameters || {});
    payload = { success: true, message: JSON.stringify(result).slice(0, 900), result };
  } catch (error) {
    resultStatus = "failed";
    logError(error);
    payload = { success: false, message: error instanceof Error ? error.message.slice(0, 900) : "Premiere operation failed." };
  }
  try {
    await queueCommandResult(command.id, payload, resultStatus);
  } catch (error) {
    logError(error);
    connected = false;
  } finally {
    currentCommand = null;
    el("job").textContent = "No command running.";
    el("operation").textContent = "—";
  }
}
const handlers = {
  async project_info(parameters) {
    const state = await inspectPremiere();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== state.project.id) throw new Error("Active Premiere project does not match the requested project.");
    return { project: state.project };
  },
  async sequence_list(parameters) {
    const state = await inspectPremiere();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== state.project.id) throw new Error("Active Premiere project does not match the requested project.");
    return { project_id: state.project.id, sequences: state.sequences };
  },
  async media_import(parameters) {
    const project = await premiere.Project.getActiveProject();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== String(project.guid)) throw new Error("Active Premiere project does not match the requested project.");
    const sourcePath = parameters.source_path;
    const token = authorizedPaths[normalizePath(sourcePath)];
    if (typeof sourcePath !== "string" || !token) throw new Error("This source has not been authorized in the Premiere panel. Use Select and import media to grant access once.");
    const sourceEntry = await localFileSystem.getEntryForPersistentToken(token);
    if (normalizePath(sourceEntry.nativePath) !== normalizePath(sourcePath)) throw new Error("The saved UXP authorization no longer matches this source path; authorize the media again.");
    if (typeof project.importFiles !== "function") throw new Error("Premiere importFiles API is unavailable.");
    const existing = await findProjectItemsByPath(await project.getRootItem(), sourcePath);
    if (existing.length) return { imported: 0, reused: true, project_item_id: existing[0].getId(), source_path: sourcePath };
    const targetBin = await project.getRootItem();
    const imported = await project.importFiles([sourceEntry.nativePath], true, targetBin, false);
    if (imported !== true) throw new Error("Premiere did not confirm media import.");
    const items = await findProjectItemsByPath(targetBin, sourcePath);
    if (!items.length) throw new Error("Premiere returned success but the imported item could not be found in the project.");
    return { imported: 1, project_item_id: items[0].getId(), source_path: sourcePath };
  },
  async sequence_create(parameters) {
    const project = await premiere.Project.getActiveProject();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== String(project.guid)) throw new Error("Active Premiere project does not match the requested project.");
    if (typeof parameters.name !== "string" || !parameters.name.trim() || parameters.name.length > 100) throw new Error("A valid sequence name is required.");
    if (typeof project.createSequence !== "function") throw new Error("Premiere createSequence API is unavailable.");
    const existing = await project.getSequences();
    if (existing.some(sequence => sequence.name === parameters.name)) throw new Error("A sequence with this name already exists; duplicate creation was prevented.");
    const presetToken = localStorage.getItem("aivideo.sequencePreset");
    if (!presetToken) throw new Error("Choose an authorized Premiere sequence preset in the panel first.");
    const preset = await localFileSystem.getEntryForPersistentToken(presetToken);
    const sequence = await project.createSequence(parameters.name, preset.nativePath);
    if (!sequence || !sequence.guid) throw new Error("Premiere did not return a created sequence.");
    return { sequence_id: String(sequence.guid), name: sequence.name };
  },
  async clip_place(parameters) {
    const project = await premiere.Project.getActiveProject();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== String(project.guid)) throw new Error("Active Premiere project changed during execution.");
    if (!parameters.sequence_id || typeof parameters.segment_id !== "string") throw new Error("A target sequence and segment ID are required.");
    const sourcePath = parameters.source_path;
    const token = authorizedPaths[normalizePath(sourcePath)];
    if (!token) throw new Error("The source media has no saved UXP authorization token.");
    const entry = await localFileSystem.getEntryForPersistentToken(token);
    if (normalizePath(entry.nativePath) !== normalizePath(sourcePath)) throw new Error("The authorized source path changed.");
    const sequenceId = typeof parameters.sequence_id === "string" ? premiere.Guid.fromString(parameters.sequence_id) : parameters.sequence_id;
    const sequence = await project.getSequence(sequenceId);
    if (!sequence) throw new Error("Target sequence no longer exists.");
    const existing = await findProjectItemsByPath(await project.getRootItem(), sourcePath);
    if (!existing.length) throw new Error("Source media was not found in the Premiere project; import it before placement.");
    const projectItem = existing[0];
    const sourceIn = Number(parameters.source_in_seconds);
    const sourceOut = Number(parameters.source_out_seconds);
    const timelineStart = Number(parameters.timeline_start_seconds);
    if (![sourceIn, sourceOut, timelineStart].every(Number.isFinite) || sourceIn < 0 || sourceOut <= sourceIn || timelineStart < 0) throw new Error("Clip timing parameters are invalid.");
    const segmentKey = `aivideo.segment.${String(project.guid)}.${parameters.sequence_id}.${parameters.segment_id}`;
    const prior = localStorage.getItem(segmentKey);
    const forceRePlace = parameters.force_replace === true || parameters.force_re_place === true;
    if (!forceRePlace && prior === "complete") throw new Error("This segment was already placed; duplicate insertion was prevented.");
    if (!forceRePlace && prior === "running") throw new Error("This segment may have been inserted before interruption; its state is uncertain and it will not be repeated.");
    if (forceRePlace) localStorage.removeItem(segmentKey);
    localStorage.setItem(segmentKey, "running");
    const editor = premiere.SequenceEditor.getEditor(sequence);
    let committed = false;
    project.lockedAccess(() => {
      committed = project.executeTransaction(compound => {
        const trim = projectItem.createSetInOutPointsAction(premiere.TickTime.createWithSeconds(sourceIn), premiere.TickTime.createWithSeconds(sourceOut));
        const insert = editor.createInsertProjectItemAction(projectItem, premiere.TickTime.createWithSeconds(timelineStart), parameters.video_track_index ?? 0, parameters.audio_track_index ?? 0, true);
        if (!trim || !insert || compound.addAction(trim) === false || compound.addAction(insert) === false) throw new Error("Premiere could not create the clip insertion actions.");
      }, `AI plan · place ${parameters.segment_id}`);
    });
    if (committed !== true) throw new Error("Premiere did not confirm the clip insertion transaction.");
    const track = await sequence.getVideoTrack(parameters.video_track_index ?? 0);
    const trackItems = await track.getTrackItems(premiere.Constants.TrackItemType.CLIP, false);
    const inserted = await Promise.all(trackItems.map(async item => ({ item, projectItem: await item.getProjectItem(), start: await item.getStartTime() })));
    const confirmed = inserted.some(item => item.projectItem.getId() === projectItem.getId() && Math.abs(item.start.seconds - timelineStart) < 0.05);
    if (!confirmed) throw new Error("Premiere accepted the transaction but the expected timeline clip could not be confirmed.");
    localStorage.setItem(segmentKey, "complete");
    return { segment_id: parameters.segment_id, sequence_id: parameters.sequence_id, project_item_id: projectItem.getId(), timeline_start_seconds: timelineStart, source_in_seconds: sourceIn, source_out_seconds: sourceOut, confirmed: true };
  },
  async export(parameters) {
    const project = await premiere.Project.getActiveProject();
    if (parameters.premiere_project_id && parameters.premiere_project_id !== String(project.guid)) throw new Error("Active Premiere project changed before export.");
    const sequenceId = typeof parameters.sequence_id === "string" ? premiere.Guid.fromString(parameters.sequence_id) : parameters.sequence_id;
    const sequence = await project.getSequence(sequenceId);
    if (!sequence) throw new Error("Export sequence no longer exists.");
    const output = await localFileSystem.getEntryForPersistentToken(localStorage.getItem("aivideo.exportFile"));
    const preset = await localFileSystem.getEntryForPersistentToken(localStorage.getItem("aivideo.exportPreset"));
    const outputBefore = await output.getMetadata();
    if (outputBefore.size > 0) throw new Error("The selected export file already contains data. Select a new output file to prevent overwrite.");
    const manager = premiere.EncoderManager.getManager();
    el("operation").textContent = "Exporting with Premiere · waiting for render completion";
    await exportAndWait(manager, sequence, output.nativePath, preset.nativePath);
    const outputAfter = await output.getMetadata();
    if (outputAfter.size <= 0) throw new Error("Premiere reported render completion but the selected output file is empty.");
    return { output_path: output.nativePath, size_bytes: outputAfter.size, sequence_id: parameters.sequence_id, confirmed: true };
  },
};
function exportAndWait(manager, sequence, outputFile, presetFile) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const events = premiere.EncoderManager;
    const finish = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      premiere.EventManager.removeEventListener(manager, events.EVENT_RENDER_COMPLETE, onComplete, false);
      premiere.EventManager.removeEventListener(manager, events.EVENT_RENDER_ERROR, onError, false);
      premiere.EventManager.removeEventListener(manager, events.EVENT_RENDER_CANCEL, onCancel, false);
      error ? reject(error) : resolve();
    };
    const onComplete = () => finish();
    const onError = event => finish(new Error(`Premiere export failed: ${typeof event?.message === "string" ? event.message : "Premiere reported a render error."}`));
    const onCancel = () => finish(new Error("Premiere export was cancelled."));
    const timeout = setTimeout(() => finish(new Error("Timed out waiting for Premiere render completion; export state is uncertain and will not be retried automatically.")), 30 * 60 * 1000);
    try {
      premiere.EventManager.addEventListener(manager, events.EVENT_RENDER_COMPLETE, onComplete, false);
      premiere.EventManager.addEventListener(manager, events.EVENT_RENDER_ERROR, onError, false);
      premiere.EventManager.addEventListener(manager, events.EVENT_RENDER_CANCEL, onCancel, false);
      manager.exportSequence(sequence, premiere.Constants.ExportType.IMMEDIATELY, outputFile, presetFile, true).then(accepted => {
        if (accepted !== true) finish(new Error("Premiere did not accept the export request."));
      }).catch(error => finish(error));
    } catch (error) { finish(error); }
  });
}
async function pollCommand() {
  const command = await request("/editing-engine/uxp/commands/next");
  if (!command) return;
  if (!capabilities.includes(command.operation) || !handlers[command.operation]) {
    await queueCommandResult(command.id, { success: false, message: `Operation '${command.operation}' is not implemented and capability-gated in this plugin.` }, "failed");
    return;
  }
  await executeCommand(command);
}
function disconnect() {
  connected = false;
  timers.forEach(clearInterval); timers = [];
  el("badge").textContent = "Disconnected";
  el("badge").classList.remove("connected");
}
function markDisconnected(error) {
  connected = false;
  el("badge").textContent = "Disconnected · reconnecting";
  el("badge").classList.remove("connected");
  if (error) logError(error);
}
async function connect() {
  try {
    backend = safeBackend(el("backend").value);
    localStorage.setItem("aivideo.backend", backend);
    await heartbeatAndRender();
    timers = [setInterval(() => heartbeatAndRender().catch(markDisconnected), 5000), setInterval(() => { if (connected && !currentCommand) pollCommand().catch(markDisconnected); }, 1000)];
  } catch (error) { disconnect(); logError(error); el("project").textContent = "Unavailable"; }
}
el("backend").value = localStorage.getItem("aivideo.backend") || backend;
el("connect").addEventListener("click", () => connected ? disconnect() : void connect());
el("refresh").addEventListener("click", () => heartbeatAndRender().catch(logError));
el("import-media").addEventListener("click", async () => {
  try {
    const picked = await localFileSystem.getFileForOpening({ allowMultiple: true });
    const files = Array.isArray(picked) ? picked : picked ? [picked] : [];
    if (!files.length) return;
    const project = await premiere.Project.getActiveProject();
    if (!project || typeof project.importFiles !== "function") throw new Error("Premiere media import API is unavailable.");
    for (const file of files) await rememberAuthorizedEntry(file);
    const targetBin = await project.getRootItem();
    const ok = await project.importFiles(files.map(file => file.nativePath), true, targetBin, false);
    if (ok !== true) throw new Error("Premiere did not confirm media import.");
    el("job").textContent = `Imported ${files.length} selected file(s).`;
    await heartbeatAndRender();
  } catch (error) { logError(error); }
});
el("sequence-preset").addEventListener("click", async () => {
  try {
    const file = await localFileSystem.getFileForOpening({ types: ["sqpreset"] });
    if (!file) return;
    localStorage.setItem("aivideo.sequencePreset", await localFileSystem.createPersistentToken(file));
    el("sequence-preset-status").textContent = `Authorized: ${file.name}`;
    await heartbeatAndRender();
  } catch (error) { logError(error); }
});
el("export-preset").addEventListener("click", async () => {
  try {
    const file = await localFileSystem.getFileForOpening({ types: ["epr"] });
    if (!file) return;
    localStorage.setItem("aivideo.exportPreset", await localFileSystem.createPersistentToken(file));
    el("export-preset-status").textContent = `Authorized: ${file.name}`;
    await heartbeatAndRender();
  } catch (error) { logError(error); }
});
el("export-file").addEventListener("click", async () => {
  try {
    const file = await localFileSystem.getFileForSaving("ai-edit.mp4", { types: ["mp4", "mov"] });
    if (!file) return;
    localStorage.setItem("aivideo.exportFile", await localFileSystem.createPersistentToken(file));
    el("export-file-status").textContent = `Authorized output: ${file.name}`;
    await heartbeatAndRender();
  } catch (error) { logError(error); }
});
heartbeatAndRender().catch(error => { el("project").textContent = "Premiere project unavailable"; logError(error); });
