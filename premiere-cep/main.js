/* AI Video Automation - Premiere Pro CEP Panel Logic.
 * Targets the existing local FastAPI backend contract without modifying premiere-uxp/.
 */
(function () {
  "use strict";

  var PLUGIN_ID = "com.aivideoautomation.premiere.cep";
  var PLUGIN_VERSION = "0.1.0";
  var csInterface = new window.CSInterface();
  var fs = loadNodeFs();
  var INSTANCE_ID = loadInstanceId();
  var seen = loadJson("aivideo.cep.commands", {});
  var authorizedPaths = loadJson("aivideo.cep.authorizedPaths", {});
  var pendingResults = loadJson("aivideo.cep.pendingResults", {});
  var sequencePresetPath = localStorage.getItem("aivideo.cep.sequencePresetPath") || "";
  var exportPresetPath = localStorage.getItem("aivideo.cep.exportPresetPath") || "";
  var exportFilePath = localStorage.getItem("aivideo.cep.exportFilePath") || "";
  var errors = [];
  var backend = "http://127.0.0.1:8008";
  var connected = false;
  var timers = [];
  var currentCommand = null;
  var capabilities = [];

  function el(id) {
    return document.getElementById(id);
  }

  function loadNodeFs() {
    try {
      if (typeof require === "function") return require("fs");
      if (window.cep_node && typeof window.cep_node.require === "function") return window.cep_node.require("fs");
    } catch (_error) {
      /* Node integration disabled; fallback relies on ExtendScript checks */
    }
    return null;
  }

  function loadInstanceId() {
    var key = "aivideo.cep.instance";
    var id = localStorage.getItem(key);
    if (!id) {
      id = "cep-" + Date.now() + "-" + Math.random().toString(36).slice(2);
      localStorage.setItem(key, id);
    }
    return id;
  }

  function loadJson(key, fallback) {
    try {
      return JSON.parse(localStorage.getItem(key) || "null") || fallback;
    } catch (_error) {
      return fallback;
    }
  }

  function saveJson(key, value) {
    localStorage.setItem(key, JSON.stringify(value));
  }

  function normalizePath(value) {
    return String(value || "").replace(/\\/g, "/").toLowerCase();
  }

  function fileExists(filePath) {
    if (!filePath) return false;
    if (fs) {
      try { return fs.statSync(filePath).isFile(); } catch (_error) { return false; }
    }
    return true;
  }

  function baseName(filePath) {
    return String(filePath || "").replace(/\\/g, "/").split("/").pop() || filePath;
  }

  function toJsStringLiteral(value) {
    return JSON.stringify(String(value))
      .replace(/\u2028/g, "\\u2028")
      .replace(/\u2029/g, "\\u2029");
  }

  function callHost(action, params) {
    return new Promise(function (resolve, reject) {
      var script = "AIVideoCEP.dispatch(" + toJsStringLiteral(action) + "," + toJsStringLiteral(JSON.stringify(params || {})) + ")";
      csInterface.evalScript(script, function (raw) {
        if (!raw || raw === window.CSInterface.EvalScript_ErrMessage) {
          reject(new Error("ExtendScript error while executing '" + action + "'."));
          return;
        }
        var parsed;
        try {
          parsed = JSON.parse(raw);
        } catch (_error) {
          reject(new Error("Invalid response from Premiere ExtendScript: " + String(raw).slice(0, 240)));
          return;
        }
        if (!parsed.ok) {
          reject(new Error(parsed.error || "Premiere ExtendScript operation failed."));
          return;
        }
        resolve(parsed.data);
      });
    });
  }

  function rememberAuthorizedPath(filePath) {
    authorizedPaths[normalizePath(filePath)] = filePath;
    saveJson("aivideo.cep.authorizedPaths", authorizedPaths);
  }

  function rememberCommand(id, status) {
    var keys;
    seen[id] = status;
    keys = Object.keys(seen);
    while (keys.length > 200) delete seen[keys.shift()];
    saveJson("aivideo.cep.commands", seen);
  }

  function persistPendingResults() {
    saveJson("aivideo.cep.pendingResults", pendingResults);
  }

  function safeBackend(value) {
    var url = new URL(value);
    if (
      url.protocol !== "http:" ||
      ["127.0.0.1", "localhost"].indexOf(url.hostname) === -1 ||
      url.username ||
      url.password ||
      url.pathname !== "/" ||
      url.search ||
      url.hash
    ) {
      throw new Error("Backend must be a local HTTP address such as http://127.0.0.1:8008.");
    }
    return url.origin;
  }

  async function request(path, method, body) {
    var opts = { method: method || "GET" };
    if (body !== undefined) {
      opts.headers = { "content-type": "application/json" };
      opts.body = JSON.stringify(body);
    }
    var response = await fetch(backend + path, opts);
    if (!response.ok) {
      var text = await response.text().catch(function () { return ""; });
      throw new Error((method || "GET") + " " + path + ": HTTP " + response.status + " " + text.slice(0, 300));
    }
    return response.status === 204 ? null : response.json();
  }

  function logError(error) {
    var msg = new Date().toLocaleTimeString() + " · " + (error instanceof Error ? error.message : String(error));
    errors.unshift(msg);
    errors.splice(5);
    el("errors").replaceChildren.apply(
      el("errors"),
      errors.map(function (text) {
        var li = document.createElement("li");
        li.textContent = text;
        return li;
      })
    );
  }

  function renderErrors() {
    el("errors").replaceChildren.apply(el("errors"), errors.map(function (entry) {
      var li = document.createElement("li");
      li.textContent = entry.time + " · " + entry.message + (entry.count > 1 ? " (×" + entry.count + ")" : "");
      return li;
    }));
    if (!errors.length) {
      var empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "None";
      el("errors").appendChild(empty);
    }
  }

  function logError(error) {
    var message = error instanceof Error ? error.message : String(error);
    var existing = errors.find(function (entry) { return entry.message === message; });
    if (existing) {
      existing.count += 1;
      existing.time = new Date().toLocaleTimeString();
    } else {
      errors.unshift({ message: message, time: new Date().toLocaleTimeString(), count: 1 });
      errors.splice(5);
    }
    renderErrors();
  }

  function clearStaleConnectionErrors() {
    errors = errors.filter(function (entry) {
      return !/failed to fetch|networkerror|backend.*not responding|could not reach.*backend/i.test(entry.message);
    });
    renderErrors();
  }

  function renderAuthorizedMedia(paths) {
    var list = el("authorized-media");
    var rows = paths || [];
    list.replaceChildren();
    if (!rows.length) {
      var empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "No files authorized yet. Click Select and import media into active project.";
      list.appendChild(empty);
      return;
    }
    rows.forEach(function (path) {
      var item = document.createElement("li");
      item.textContent = "Ready · " + baseName(path);
      item.title = path;
      list.appendChild(item);
    });
  }

  function renderSavedPaths() {
    el("sequence-preset-status").textContent = sequencePresetPath
      ? (fileExists(sequencePresetPath) ? "Selected: " + baseName(sequencePresetPath) : "Missing preset: " + baseName(sequencePresetPath))
      : "Sequence preset not selected; sequence creation is blocked.";
    el("export-preset-status").textContent = exportPresetPath
      ? (fileExists(exportPresetPath) ? "Selected: " + baseName(exportPresetPath) : "Missing preset: " + baseName(exportPresetPath))
      : "Export preset not selected.";
    el("export-file-status").textContent = exportFilePath
      ? "Output file: " + exportFilePath
      : "Output file not selected.";
  }

  async function inspectPremiere() {
    var data = await callHost("inspect", {});
    var hostEnv = csInterface.getHostEnvironment();
    var hostVersion = (hostEnv && hostEnv.appVersion) || data.hostVersion || "unknown";
    var caps = [];
    var apiCaps = data.apiCapabilities || [];
    if (apiCaps.indexOf("project_info") !== -1) caps.push("project_info");
    if (apiCaps.indexOf("sequence_list") !== -1) caps.push("sequence_list");
    if (apiCaps.indexOf("media_import") !== -1) caps.push("media_import");
    if (apiCaps.indexOf("sequence_create") !== -1 && fileExists(sequencePresetPath)) caps.push("sequence_create");
    if (apiCaps.indexOf("clip_place") !== -1) caps.push("clip_place");
    if (apiCaps.indexOf("export") !== -1 && fileExists(exportPresetPath) && Boolean(exportFilePath)) caps.push("export");
    return {
      hostVersion: hostVersion,
      project: data.project,
      activeSequence: data.activeSequence || null,
      sequences: data.sequences || [],
      sequenceDiagnostics: data.sequenceDiagnostics || {
        activeSequence: data.activeSequence || null,
        projectSequences: { numSequences: (data.sequences || []).length, items: data.sequences || [] },
      },
      capabilities: caps,
    };
  }

  function getAuthorizedMediaPaths() {
    var paths = [];
    var keys = Object.keys(authorizedPaths);
    var i;
    var p;
    for (i = 0; i < keys.length; i += 1) {
      p = authorizedPaths[keys[i]];
      if (fileExists(p)) paths.push(p);
    }
    return paths;
  }

  async function flushPendingResults() {
    var ids = Object.keys(pendingResults);
    var i;
    var id;
    var pending;
    var saved;
    for (i = 0; i < ids.length; i += 1) {
      id = ids[i];
      pending = pendingResults[id];
      try {
        await request("/editing-engine/commands/" + encodeURIComponent(id) + "/result", "POST", pending.payload);
      } catch (postError) {
        saved = await request("/editing-engine/commands/" + encodeURIComponent(id)).catch(function () {
          throw postError;
        });
        if (!saved || ["succeeded", "failed"].indexOf(saved.status) === -1) throw postError;
        logError("Command " + id + " already has terminal backend status '" + saved.status + "'; retained Premiere result cannot replace it.");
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

  async function queueCommandResult(id, payload, status) {
    pendingResults[id] = { payload: payload, status: status };
    persistPendingResults();
    await flushPendingResults();
  }

  async function heartbeatAndRender() {
    renderSavedPaths();
    var state = await inspectPremiere();
    var authorizedMediaPaths = getAuthorizedMediaPaths();
    capabilities = state.capabilities;
    el("project").textContent = state.project.name + " · " + (state.project.path || state.project.id);
    if (!state.sequences.length) {
      var emptyLi = document.createElement("li");
      emptyLi.textContent = "No sequences";
      el("sequences").replaceChildren(emptyLi);
    } else {
      el("sequences").replaceChildren.apply(
        el("sequences"),
        state.sequences.map(function (seq) {
          var li = document.createElement("li");
          var active = state.activeSequence && state.activeSequence.id === seq.id;
          li.className = active ? "active-sequence" : "";
          li.textContent = seq.name + " � V" + (seq.videoTracks !== null ? seq.videoTracks : "?") + "/A" + (seq.audioTracks !== null ? seq.audioTracks : "?") + (active ? " � ACTIVE" : "");
          return li;
        })
      );
    }
    el("capabilities").replaceChildren.apply(
      el("capabilities"),
      state.capabilities.map(function (item) {
        var li = document.createElement("li");
        li.textContent = item + " · CEP ExtendScript handler ready";
        return li;
      })
    );
    renderAuthorizedMedia(authorizedMediaPaths);
    el("sequence-debug").textContent = JSON.stringify(state.sequenceDiagnostics, null, 2);
    await request("/editing-engine/plugin/heartbeat", "POST", {
      plugin_id: PLUGIN_ID,
      instance_id: INSTANCE_ID,
      plugin_version: PLUGIN_VERSION,
      host_version: state.hostVersion,
      bridge_type: "premiere_cep",
      capabilities: capabilities,
      project_guid: state.project.id,
      project_name: state.project.name,
      active_sequence_id: state.activeSequence ? state.activeSequence.id : null,
      active_sequence_name: state.activeSequence ? state.activeSequence.name : null,
      sequences: state.sequences,
      authorized_media_paths: authorizedMediaPaths,
    });
    await flushPendingResults();
    el("badge").textContent = "Connected (CEP)";
    el("badge").classList.add("connected");
    connected = true;
    clearStaleConnectionErrors();
  }

  var handlers = {
    project_info: function (parameters) {
      return callHost("project_info", parameters);
    },
    sequence_list: function (parameters) {
      return callHost("sequence_list", parameters);
    },
    media_import: function (parameters) {
      if (!parameters.source_path || !authorizedPaths[normalizePath(parameters.source_path)]) {
        return Promise.reject(new Error("Authorize this source in the Premiere CEP panel. Next: click “Select and import media into active project”."));
      }
      return callHost("media_import", parameters);
    },
    sequence_create: function (parameters) {
      if (!sequencePresetPath || !fileExists(sequencePresetPath)) {
        return Promise.reject(new Error("Choose a Premiere sequence preset (.sqpreset) in the CEP panel first."));
      }
      return callHost("sequence_create", Object.assign({}, parameters, { preset_path: sequencePresetPath }));
    },
    clip_place: function (parameters) {
      var segKey = "aivideo.cep.segment." + String(parameters.premiere_project_id || "") + "." + String(parameters.sequence_id || "") + "." + String(parameters.segment_id || "");
      localStorage.setItem(segKey, "running");
      return callHost("clip_place", parameters).then(function (result) {
        localStorage.setItem(segKey, "complete");
        return result;
      });
    },
    export: function (parameters) {
      if (!exportPresetPath || !fileExists(exportPresetPath)) {
        return Promise.reject(new Error("Choose a Premiere export preset (.epr) in the CEP panel first."));
      }
      if (!exportFilePath) {
        return Promise.reject(new Error("Choose an export output file in the CEP panel first."));
      }
      el("operation").textContent = "Exporting with Premiere (exportAsMediaDirect)…";
      return callHost("export", Object.assign({}, parameters, {
        preset_path: exportPresetPath,
        output_path: exportFilePath,
      }));
    },
  };

  async function executeCommand(command) {
    if (!command || !command.id || typeof command.operation !== "string") return;
    if (pendingResults[command.id]) {
      await flushPendingResults();
      return;
    }
    if (seen[command.id]) {
      if (seen[command.id] === "running") {
        await queueCommandResult(
          command.id,
          { success: false, message: "Previous CEP session recorded this command as running; outcome is uncertain, so it was not repeated." },
          "uncertain"
        );
      }
      return;
    }
    rememberCommand(command.id, "running");
    currentCommand = command.id;
    el("job").textContent = command.execution_job_id ? "Job " + command.execution_job_id : "Command " + command.id;
    el("operation").textContent = command.operation;
    var payload;
    var resultStatus = "completed";
    try {
      var result = await handlers[command.operation](command.parameters || {});
      payload = { success: true, message: JSON.stringify(result).slice(0, 900), result: result };
    } catch (error) {
      resultStatus = "failed";
      logError(error);
      payload = { success: false, message: error instanceof Error ? error.message.slice(0, 900) : "Premiere CEP operation failed." };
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

  async function pollCommand() {
    var command = await request("/editing-engine/plugin/commands/next");
    if (!command) return;
    if (capabilities.indexOf(command.operation) === -1 || !handlers[command.operation]) {
      await queueCommandResult(
        command.id,
        { success: false, message: "Operation '" + command.operation + "' is not implemented and capability-gated in this CEP plugin." },
        "failed"
      );
      return;
    }
    await executeCommand(command);
  }

  function disconnect() {
    connected = false;
    timers.forEach(clearInterval);
    timers = [];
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
      localStorage.setItem("aivideo.cep.backend", backend);
      await heartbeatAndRender();
      timers.forEach(clearInterval);
      timers = [
        setInterval(function () { heartbeatAndRender().catch(markDisconnected); }, 5000),
        setInterval(function () { if (connected && !currentCommand) pollCommand().catch(markDisconnected); }, 1000),
      ];
    } catch (error) {
      disconnect();
      logError(error);
      el("project").textContent = "Unavailable";
    }
  }

  function openFileDialog(title, types, allowMultiple) {
    if (window.cep && window.cep.fs && typeof window.cep.fs.showOpenDialogEx === "function") {
      var res = window.cep.fs.showOpenDialogEx(Boolean(allowMultiple), false, title, "", types || []);
      if (res && res.err === 0 && Array.isArray(res.data)) {
        return Promise.resolve(res.data);
      }
      return Promise.resolve([]);
    }
    var filter = types && types.length
      ? types.map(function (ext) { return ext.toUpperCase() + ":*." + ext; }).join(";")
      : "*.*";
    return callHost("pick_files", { prompt: title, filter: filter, multiple: Boolean(allowMultiple) })
      .then(function (data) { return data.paths || []; });
  }

  function saveFileDialog(title, defaultName, types) {
    if (window.cep && window.cep.fs && typeof window.cep.fs.showSaveDialogEx === "function") {
      var res = window.cep.fs.showSaveDialogEx(title, "", types || [], defaultName || "ai-edit.mp4");
      if (res && res.err === 0 && res.data) {
        return Promise.resolve(res.data);
      }
      return Promise.resolve("");
    }
    return callHost("pick_save_file", { prompt: title, filter: "MP4:*.mp4;MOV:*.mov" })
      .then(function (data) { return data.path || ""; });
  }

  el("backend").value = localStorage.getItem("aivideo.cep.backend") || backend;
  renderSavedPaths();

  el("connect").addEventListener("click", function () {
    if (connected) disconnect();
    else void connect();
  });

  el("refresh").addEventListener("click", function () {
    heartbeatAndRender().catch(logError);
  });

  el("import-media").addEventListener("click", async function () {
    try {
      var paths = await openFileDialog("Select media to import into Premiere", [], true);
      if (!paths.length) return;
      await callHost("import_selected_files", { paths: paths });
      paths.forEach(rememberAuthorizedPath);
      el("job").textContent = "Imported " + paths.length + " selected file(s).";
      await heartbeatAndRender();
    } catch (error) {
      logError(error);
    }
  });

  el("sequence-preset").addEventListener("click", async function () {
    try {
      var paths = await openFileDialog("Select Premiere sequence preset (.sqpreset)", ["sqpreset"], false);
      if (!paths.length) return;
      sequencePresetPath = paths[0];
      localStorage.setItem("aivideo.cep.sequencePresetPath", sequencePresetPath);
      renderSavedPaths();
      await heartbeatAndRender();
    } catch (error) {
      logError(error);
    }
  });

  el("export-preset").addEventListener("click", async function () {
    try {
      var paths = await openFileDialog("Select Premiere export preset (.epr)", ["epr"], false);
      if (!paths.length) return;
      exportPresetPath = paths[0];
      localStorage.setItem("aivideo.cep.exportPresetPath", exportPresetPath);
      renderSavedPaths();
      await heartbeatAndRender();
    } catch (error) {
      logError(error);
    }
  });

  el("export-file").addEventListener("click", async function () {
    try {
      var picked = await saveFileDialog("Choose export output file", "ai-edit.mp4", ["mp4", "mov"]);
      if (!picked) return;
      exportFilePath = picked;
      localStorage.setItem("aivideo.cep.exportFilePath", exportFilePath);
      renderSavedPaths();
      await heartbeatAndRender();
    } catch (error) {
      logError(error);
    }
  });

  el("clear-media").addEventListener("click", function () {
    authorizedPaths = {};
    saveJson("aivideo.cep.authorizedPaths", authorizedPaths);
    heartbeatAndRender().catch(logError);
  });

  heartbeatAndRender().catch(function (error) {
    el("project").textContent = "Premiere project unavailable";
    logError(error);
  });
})();
