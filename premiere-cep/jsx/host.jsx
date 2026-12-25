/* AI Video Automation - Premiere Pro CEP ExtendScript Host (ES3 compatible).
 * Tested target: Adobe Premiere Pro 2023 (23.x, CSXS 11) and newer.
 * Do NOT use let/const, arrow functions, template literals, or global JSON here.
 */
if (typeof AIVideoCEP === "undefined") {
  var AIVideoCEP = (function () {
    function isArray(value) {
      return Object.prototype.toString.call(value) === "[object Array]";
    }

    function escapeJsonString(str) {
      var out = '"';
      var i;
      var ch;
      var code;
      var hex;
      for (i = 0; i < str.length; i += 1) {
        ch = str.charAt(i);
        code = str.charCodeAt(i);
        if (ch === '"') out += '\\"';
        else if (ch === "\\") out += "\\\\";
        else if (ch === "\b") out += "\\b";
        else if (ch === "\f") out += "\\f";
        else if (ch === "\n") out += "\\n";
        else if (ch === "\r") out += "\\r";
        else if (ch === "\t") out += "\\t";
        else if (code < 0x20 || code === 0x2028 || code === 0x2029) {
          hex = code.toString(16);
          while (hex.length < 4) hex = "0" + hex;
          out += "\\u" + hex;
        } else {
          out += ch;
        }
      }
      return out + '"';
    }

    function jsonStringify(value) {
      var t = typeof value;
      var parts;
      var i;
      var key;
      if (value === null || t === "undefined") return "null";
      if (t === "boolean") return value ? "true" : "false";
      if (t === "number") return isFinite(value) ? String(value) : "null";
      if (t === "string") return escapeJsonString(value);
      if (isArray(value)) {
        parts = [];
        for (i = 0; i < value.length; i += 1) {
          parts.push(jsonStringify(value[i]));
        }
        return "[" + parts.join(",") + "]";
      }
      if (t === "object") {
        parts = [];
        for (key in value) {
          if (Object.prototype.hasOwnProperty.call(value, key) && typeof value[key] !== "undefined" && typeof value[key] !== "function") {
            parts.push(escapeJsonString(key) + ":" + jsonStringify(value[key]));
          }
        }
        return "{" + parts.join(",") + "}";
      }
      return "null";
    }

    /* Strict recursive-descent JSON parser (avoids eval). */
    function jsonParse(text) {
      var source = String(text);
      var at = 0;

      function fail(msg) {
        throw new Error("Invalid JSON payload: " + msg + " at index " + at);
      }

      function ch() {
        return source.charAt(at);
      }

      function skipWs() {
        var c;
        while (at < source.length) {
          c = source.charAt(at);
          if (c === " " || c === "\t" || c === "\r" || c === "\n") at += 1;
          else break;
        }
      }

      function parseString() {
        var result = "";
        var c;
        var esc;
        var hex;
        if (ch() !== '"') fail("expected '\"'");
        at += 1;
        while (at < source.length) {
          c = ch();
          if (c === '"') {
            at += 1;
            return result;
          }
          if (c === "\\") {
            at += 1;
            esc = ch();
            at += 1;
            if (esc === '"' || esc === "\\" || esc === "/") result += esc;
            else if (esc === "b") result += "\b";
            else if (esc === "f") result += "\f";
            else if (esc === "n") result += "\n";
            else if (esc === "r") result += "\r";
            else if (esc === "t") result += "\t";
            else if (esc === "u") {
              hex = source.substr(at, 4);
              if (!/^[0-9a-fA-F]{4}$/.test(hex)) fail("bad unicode escape");
              result += String.fromCharCode(parseInt(hex, 16));
              at += 4;
            } else {
              fail("bad escape");
            }
          } else {
            result += c;
            at += 1;
          }
        }
        fail("unterminated string");
      }

      function parseNumber() {
        var start = at;
        var num;
        var raw;
        if (ch() === "-") at += 1;
        while (at < source.length && /[0-9]/.test(ch())) at += 1;
        if (ch() === ".") {
          at += 1;
          while (at < source.length && /[0-9]/.test(ch())) at += 1;
        }
        if (ch() === "e" || ch() === "E") {
          at += 1;
          if (ch() === "+" || ch() === "-") at += 1;
          while (at < source.length && /[0-9]/.test(ch())) at += 1;
        }
        raw = source.substring(start, at);
        num = Number(raw);
        if (!isFinite(num) || raw === "") fail("bad number");
        return num;
      }

      function parseArray() {
        var arr = [];
        at += 1;
        skipWs();
        if (ch() === "]") {
          at += 1;
          return arr;
        }
        while (true) {
          arr.push(parseValue());
          skipWs();
          if (ch() === "]") {
            at += 1;
            return arr;
          }
          if (ch() !== ",") fail("expected ',' or ']'");
          at += 1;
          skipWs();
        }
      }

      function parseObject() {
        var obj = {};
        var key;
        at += 1;
        skipWs();
        if (ch() === "}") {
          at += 1;
          return obj;
        }
        while (true) {
          skipWs();
          key = parseString();
          skipWs();
          if (ch() !== ":") fail("expected ':'");
          at += 1;
          obj[key] = parseValue();
          skipWs();
          if (ch() === "}") {
            at += 1;
            return obj;
          }
          if (ch() !== ",") fail("expected ',' or '}'");
          at += 1;
        }
      }

      function parseValue() {
        var c;
        skipWs();
        c = ch();
        if (c === "{") return parseObject();
        if (c === "[") return parseArray();
        if (c === '"') return parseString();
        if (c === "-" || /[0-9]/.test(c)) return parseNumber();
        if (source.substr(at, 4) === "true") { at += 4; return true; }
        if (source.substr(at, 5) === "false") { at += 5; return false; }
        if (source.substr(at, 4) === "null") { at += 4; return null; }
        fail("unexpected character '" + c + "'");
      }

      var value = parseValue();
      skipWs();
      if (at !== source.length) fail("trailing content");
      return value;
    }

    function normalizePath(value) {
      return String(value || "").replace(/\\/g, "/").toLowerCase();
    }

    function trimString(value) {
      return String(value || "").replace(/^\s+|\s+$/g, "");
    }

    function errorMessage(err) {
      if (err && typeof err.message === "string" && err.message) return err.message;
      return String(err);
    }

    function getActiveProject(expectedProjectId) {
      var project = app && app.project ? app.project : null;
      var guid;
      if (!project) {
        throw new Error("Open a Premiere project to connect the execution bridge.");
      }
      guid = String(project.documentID || "");
      if (!guid) {
        throw new Error("Premiere active project documentID is unavailable.");
      }
      if (expectedProjectId && String(expectedProjectId) !== guid) {
        throw new Error("Active Premiere project does not match the requested project.");
      }
      return project;
    }

    function listSequences(project) {
      var list = [];
      var seen = {};
      var count;
      var i;
      var seq;
      var id;
      if (!project || !project.sequences) return list;
      count = project.sequences.numSequences || 0;
      for (i = 0; i < count; i += 1) {
        seq = project.sequences[i];
        if (!seq) continue;
        id = String(seq.sequenceID || "");
        if (!id || seen[id]) continue;
        seen[id] = true;
        list.push({
          id: id,
          name: String(seq.name || ""),
          videoTracks: seq.videoTracks ? seq.videoTracks.numTracks : null,
          audioTracks: seq.audioTracks ? seq.audioTracks.numTracks : null
        });
      }
      return list;
    }

    function rawSequenceFields(sequence) {
      if (!sequence) return null;
      var videoTracks = null;
      var audioTracks = null;
      var name = "";
      var sequenceID = "";
      try { name = String(sequence.name || ""); } catch (_nameError) {}
      try { sequenceID = String(sequence.sequenceID || ""); } catch (_sequenceIdError) {}
      try { videoTracks = sequence.videoTracks ? sequence.videoTracks.numTracks : null; } catch (_videoTracksError) {}
      try { audioTracks = sequence.audioTracks ? sequence.audioTracks.numTracks : null; } catch (_audioTracksError) {}
      return {
        name: name,
        sequenceID: sequenceID,
        videoTracks: { numTracks: videoTracks },
        audioTracks: { numTracks: audioTracks }
      };
    }

    function findSequenceById(project, sequenceId) {
      var target = String(sequenceId || "");
      var count = project && project.sequences ? project.sequences.numSequences || 0 : 0;
      var i;
      var seq;
      for (i = 0; i < count; i += 1) {
        seq = project.sequences[i];
        if (seq && String(seq.sequenceID || "") === target) return seq;
      }
      return null;
    }

    function findSequenceByName(project, name) {
      var count = project && project.sequences ? project.sequences.numSequences || 0 : 0;
      var i;
      var seq;
      for (i = 0; i < count; i += 1) {
        seq = project.sequences[i];
        if (seq && String(seq.name || "") === name) return seq;
      }
      return null;
    }

    function findProjectItemsByPath(folder, sourcePath, output) {
      var target = normalizePath(sourcePath);
      var count;
      var i;
      var item;
      var mediaPath;
      if (!folder || !folder.children) return output;
      count = folder.children.numItems || 0;
      for (i = 0; i < count; i += 1) {
        item = folder.children[i];
        if (!item) continue;
        if (typeof ProjectItemType !== "undefined" && item.type === ProjectItemType.BIN) {
          findProjectItemsByPath(item, sourcePath, output);
        } else {
          try {
            mediaPath = item.getMediaPath();
            if (mediaPath && normalizePath(mediaPath) === target) {
              output.push(item);
            }
          } catch (_ignore) {
            /* sequence, synthetic item, or offline media without a path */
          }
        }
      }
      return output;
    }

    function makeTime(seconds) {
      var t = new Time();
      t.seconds = seconds;
      return t;
    }

    function clipMatches(trackItem, projectItemId, timelineStart) {
      var clipItem = trackItem ? trackItem.projectItem : null;
      var start = trackItem && trackItem.start ? Number(trackItem.start.seconds) : NaN;
      return Boolean(clipItem && String(clipItem.nodeId || "") === String(projectItemId || "") && isFinite(start) && Math.abs(start - timelineStart) < 0.05);
    }

    function matchingClipCount(track, projectItemId, timelineStart) {
      var count = 0;
      var i;
      if (!track || !track.clips) return count;
      for (i = 0; i < track.clips.numItems; i += 1) if (clipMatches(track.clips[i], projectItemId, timelineStart)) count += 1;
      return count;
    }

    function removeMatchingClips(track, projectItemId, timelineStart) {
      var removed = 0;
      var i;
      var clip;
      if (!track || !track.clips) return removed;
      for (i = track.clips.numItems - 1; i >= 0; i -= 1) {
        clip = track.clips[i];
        if (clipMatches(clip, projectItemId, timelineStart) && typeof clip.remove === "function") {
          clip.remove(false, false);
          removed += 1;
        }
      }
      return removed;
    }

    function removeProjectItemClips(track, projectItemId) {
      var removed = 0;
      var i;
      var clip;
      var item;
      if (!track || !track.clips) return removed;
      for (i = track.clips.numItems - 1; i >= 0; i -= 1) {
        clip = track.clips[i];
        item = clip ? clip.projectItem : null;
        if (item && String(item.nodeId || "") === String(projectItemId || "") && typeof clip.remove === "function") {
          clip.remove(false, false);
          removed += 1;
        }
      }
      return removed;
    }

    function removeNewLinkedAudio(sequence, projectItemId, timelineStart, previousCounts) {
      var trackIndex;
      var track;
      var baseline;
      var current;
      var extra;
      var i;
      var clip;
      if (!sequence || !sequence.audioTracks) return;
      for (trackIndex = 0; trackIndex < sequence.audioTracks.numTracks; trackIndex += 1) {
        track = sequence.audioTracks[trackIndex];
        baseline = previousCounts[trackIndex] || 0;
        current = matchingClipCount(track, projectItemId, timelineStart);
        extra = current - baseline;
        for (i = track.clips.numItems - 1; i >= 0 && extra > 0; i -= 1) {
          clip = track.clips[i];
          if (clipMatches(clip, projectItemId, timelineStart) && typeof clip.remove === "function") {
            clip.remove(false, false);
            extra -= 1;
          }
        }
      }
    }

    function inspect(params) {
      var project = getActiveProject(params.premiere_project_id);
      var capabilities = ["project_info"];
      var sequences = listSequences(project);
      var activeSequence = null;
      var resolvedActiveSequence = null;
      var rawAppActiveSequence = null;
      var rawProjectActiveSequence = null;
      try { rawAppActiveSequence = app.project.activeSequence || null; } catch (_appActiveSequenceError) {}
      try { rawProjectActiveSequence = project.activeSequence || null; } catch (_projectActiveSequenceError) {}
      activeSequence = rawAppActiveSequence || rawProjectActiveSequence;
      resolvedActiveSequence = activeSequence;
      if (!resolvedActiveSequence && params.target_sequence_id) resolvedActiveSequence = findSequenceById(project, params.target_sequence_id);
      if (!resolvedActiveSequence && sequences.length) resolvedActiveSequence = findSequenceById(project, sequences[0].id);
      var rawSequences = [];
      var appProjectSequences = null;
      var activeFields;
      try { appProjectSequences = app.project.sequences || null; } catch (_appSequencesError) {}
      appProjectSequences = appProjectSequences || project.sequences;
      var sequenceCount = appProjectSequences ? (appProjectSequences.numSequences || 0) : 0;
      var sequenceIndex;
      for (sequenceIndex = 0; sequenceIndex < sequenceCount; sequenceIndex += 1) {
        rawSequences.push(rawSequenceFields(appProjectSequences[sequenceIndex]));
      }
      activeFields = rawSequenceFields(resolvedActiveSequence);
      if (project.sequences) capabilities.push("sequence_list");
      if (typeof project.importFiles === "function" && project.rootItem) capabilities.push("media_import");
      if (typeof project.createNewSequenceFromClips === "function" || typeof project.createNewSequenceFromPreset === "function") capabilities.push("sequence_create");
      if (project.sequences) capabilities.push("clip_place");
      capabilities.push("export");
      return {
        hostVersion: app.version ? String(app.version) : "unknown",
        project: {
          id: String(project.documentID || ""),
          name: String(project.name || "Untitled"),
          path: String(project.path || "")
        },
        activeSequence: activeFields ? { id: activeFields.sequenceID, sequenceID: activeFields.sequenceID, name: activeFields.name, videoTracks: activeFields.videoTracks.numTracks, audioTracks: activeFields.audioTracks.numTracks, fallback: !activeSequence } : null,
        sequences: sequences,
        sequenceDiagnostics: {
          activeSequence: rawSequenceFields(rawAppActiveSequence),
          projectActiveSequence: rawSequenceFields(rawProjectActiveSequence),
          appProjectSequences: { numSequences: sequenceCount, items: rawSequences },
          projectSequences: { numSequences: sequenceCount, items: rawSequences }
        },
        apiCapabilities: capabilities
      };
    }

    function mediaImport(params) {
      var project = getActiveProject(params.premiere_project_id);
      var sourcePath = params.source_path;
      var file;
      var existing;
      var imported;
      var items;
      if (typeof sourcePath !== "string" || !sourcePath) {
        throw new Error("A valid source_path is required for media_import.");
      }
      file = new File(sourcePath);
      if (!file.exists) {
        throw new Error("Source media file does not exist: " + sourcePath);
      }
      existing = findProjectItemsByPath(project.rootItem, sourcePath, []);
      if (existing.length > 0) {
        return {
          imported: 0,
          reused: true,
          project_item_id: String(existing[0].nodeId || ""),
          source_path: sourcePath
        };
      }
      imported = project.importFiles([file.fsName], true, project.rootItem, false);
      if (imported !== true) {
        throw new Error("Premiere did not confirm media import.");
      }
      items = findProjectItemsByPath(project.rootItem, sourcePath, []);
      if (items.length === 0) {
        throw new Error("Premiere returned success but the imported item could not be found in the project.");
      }
      return {
        imported: 1,
        project_item_id: String(items[0].nodeId || ""),
        source_path: sourcePath
      };
    }

    function sequenceCreate(params) {
      var project = getActiveProject(params.premiere_project_id);
      var name = params.name;
      var presetPath = params.preset_path;
      var presetFile;
      var created;
      var primaryItems;
      var sequenceCollection;
      var tracksCreated = [];
      var requiredVideo = Math.max(1, Number(params.required_video_tracks || 1));
      var requiredAudio = Math.max(1, Number(params.required_audio_tracks || 1));
      var videoIndex;
      var audioIndex;
      var addError = "";
      if (typeof name !== "string" || !trimString(name) || name.length > 100) {
        throw new Error("A valid sequence name is required.");
      }
      if (findSequenceByName(project, name)) {
        throw new Error("A sequence with this name already exists; duplicate creation was prevented.");
      }
      if (typeof presetPath === "string" && presetPath) {
        presetFile = new File(presetPath);
        if (!presetFile.exists) throw new Error("Selected sequence preset file was not found: " + presetPath);
        project.createNewSequenceFromPreset(name, presetFile.fsName);
      } else {
        if (typeof project.createNewSequenceFromClips !== "function") {
          throw new Error("This Premiere version cannot create a sequence from footage through ExtendScript. Create a sequence manually from the primary camera clip, then select it in ThePodProduction.");
        }
        if (typeof params.primary_camera_source_path !== "string" || !params.primary_camera_source_path) throw new Error("Automatic sequence creation needs an accessible primary camera clip.");
        primaryItems = findProjectItemsByPath(project.rootItem, params.primary_camera_source_path, []);
        if (!primaryItems.length) throw new Error("The primary camera clip was not imported into the Premiere project before automatic sequence creation.");
        var sequenceCreated = project.createNewSequenceFromClips(name, [primaryItems[0]], project.rootItem);
        if (!sequenceCreated) throw new Error("Premiere declined to create a sequence from the primary camera clip.");
        created = sequenceCreated;
      }
      created = created || findSequenceByName(project, name);
      if (!created || !created.sequenceID) {
        throw new Error("Premiere did not create the requested sequence.");
      }
      function clearSeedClips(sequence) {
        var groups = [sequence.videoTracks, sequence.audioTracks];
        var groupIndex;
        var trackIndex;
        var clipIndex;
        var track;
        var item;
        for (groupIndex = 0; groupIndex < groups.length; groupIndex += 1) {
          for (trackIndex = 0; groups[groupIndex] && trackIndex < groups[groupIndex].numTracks; trackIndex += 1) {
            track = groups[groupIndex][trackIndex];
            for (clipIndex = track && track.clips ? track.clips.numItems - 1 : -1; clipIndex >= 0; clipIndex -= 1) {
              item = track.clips[clipIndex];
              if (!item || typeof item.remove !== "function") throw new Error("Premiere created a footage-matched sequence but ExtendScript could not clear its seed clip safely. Remove the initial clip manually before retrying.");
              item.remove(false, false);
            }
          }
        }
      }
      if (!presetPath) clearSeedClips(created);
      function ensureTrackCount(collection, required, kind) {
        var tries = 0;
        while (collection && collection.numTracks < required && tries < required + 2) {
          try {
            if (typeof collection.add === "function") collection.add();
            else if (typeof collection.addTrack === "function") collection.addTrack();
            else break;
          } catch (trackError) { addError = errorMessage(trackError); break; }
          tries += 1;
        }
        if (!collection || collection.numTracks < required) {
          throw new Error("Premiere created sequence '" + name + "' from the primary camera clip, but it has " + (collection ? collection.numTracks : 0) + " " + kind + " tracks and needs " + required + ". Premiere Pro 2023 ExtendScript did not expose a working track-add method" + (addError ? " (" + addError + ")" : "") + ". Add the missing " + kind + " tracks in Premiere, then retry using this sequence.");
        }
      }
      sequenceCollection = created;
      var videoBefore = created.videoTracks ? created.videoTracks.numTracks : 0;
      var audioBefore = created.audioTracks ? created.audioTracks.numTracks : 0;
      ensureTrackCount(created.videoTracks, requiredVideo, "video");
      ensureTrackCount(created.audioTracks, requiredAudio, "audio");
      for (videoIndex = videoBefore; videoIndex < created.videoTracks.numTracks; videoIndex += 1) tracksCreated.push("V" + (videoIndex + 1));
      for (audioIndex = audioBefore; audioIndex < created.audioTracks.numTracks; audioIndex += 1) tracksCreated.push("A" + (audioIndex + 1));
      return {
        sequence_id: String(created.sequenceID),
        name: String(created.name),
        video_tracks_available: created.videoTracks ? created.videoTracks.numTracks : 0,
        audio_tracks_available: created.audioTracks ? created.audioTracks.numTracks : 0,
        tracks_created: tracksCreated,
        created_from_primary_camera: !presetPath,
        note: "Sequence dimensions and frame rate match the primary camera clip."
      };
    }

    function clipPlace(params) {
      var project = getActiveProject(params.premiere_project_id);
      var sequenceId = params.sequence_id;
      var segmentId = params.segment_id;
      var sourcePath = params.source_path;
      var sourceIn = Number(params.source_in_seconds);
      var sourceOut = Number(params.source_out_seconds);
      var timelineStart = Number(params.timeline_start_seconds);
      var videoTrackIndex = typeof params.video_track_index === "number" ? params.video_track_index : 0;
      var audioTrackIndex = typeof params.audio_track_index === "number" ? params.audio_track_index : 0;
      var sequence;
      var items;
      var projectItem;
      var videoTrack;
      var audioTrack;
      var targetTrack;
      var confirmed = false;
      var i;
      var clip;
      var clipStart;
      var clipItem;
      var previousAudioCounts = [];
      var existingTrackClip;
      var scaleWarning = "";
      var sequenceSettings = null;
      var needsScale = false;
      var projectItemScaleApplied = false;

      if (!sequenceId || typeof segmentId !== "string") {
        throw new Error("A target sequence and segment ID are required.");
      }
      if (typeof sourcePath !== "string" || !sourcePath) {
        throw new Error("A valid source_path is required.");
      }
      if (!isFinite(sourceIn) || !isFinite(sourceOut) || !isFinite(timelineStart) || sourceIn < 0 || sourceOut <= sourceIn || timelineStart < 0) {
        throw new Error("Clip timing parameters are invalid.");
      }
      sequence = findSequenceById(project, sequenceId);
      if (!sequence) {
        throw new Error("Target sequence no longer exists.");
      }
      items = findProjectItemsByPath(project.rootItem, sourcePath, []);
      if (items.length === 0) {
        throw new Error("Source media was not found in the Premiere project; import it before placement.");
      }
      projectItem = items[0];
      if (videoTrackIndex >= 0 && params.source_width && params.source_height) {
        try {
          sequenceSettings = typeof sequence.getSettings === "function" ? sequence.getSettings() : null;
          needsScale = Boolean(sequenceSettings && ((Number(sequenceSettings.videoFrameWidth) && Number(sequenceSettings.videoFrameWidth) !== Number(params.source_width)) || (Number(sequenceSettings.videoFrameHeight) && Number(sequenceSettings.videoFrameHeight) !== Number(params.source_height))));
        } catch (_scaleCheckError) {}
      }
      if (needsScale && typeof projectItem.setScaleToFrameSize === "function") {
        try { projectItem.setScaleToFrameSize(); projectItemScaleApplied = true; }
        catch (projectItemScaleError) { scaleWarning = "Premiere could not enable Set to Frame Size on the source item: " + errorMessage(projectItemScaleError); }
      }

      /* Clear previous in/out points first so shrinking/moving a reused clip cannot clamp. */
      try { projectItem.clearInPoint(4); } catch (_e1) {}
      try { projectItem.clearOutPoint(4); } catch (_e2) {}
      projectItem.setInPoint(sourceIn, 4);
      projectItem.setOutPoint(sourceOut, 4);

      videoTrack = sequence.videoTracks && videoTrackIndex < sequence.videoTracks.numTracks ? sequence.videoTracks[videoTrackIndex] : null;
      audioTrack = sequence.audioTracks && audioTrackIndex < sequence.audioTracks.numTracks ? sequence.audioTracks[audioTrackIndex] : null;
      if (videoTrackIndex >= 0 && !videoTrack) {
        throw new Error("Requested V" + (videoTrackIndex + 1) + " does not exist in this sequence preset. Choose a preset with enough video tracks; Premiere did not place the clip.");
      }
      if (videoTrackIndex < 0 && !audioTrack) {
        throw new Error("Requested A" + (audioTrackIndex + 1) + " does not exist in this sequence preset. Premiere did not place the clip.");
      }
      if (videoTrack && audioTrackIndex >= 0 && !audioTrack) {
        throw new Error("Requested A" + (audioTrackIndex + 1) + " does not exist in this sequence. Choose a sequence with at least " + (audioTrackIndex + 1) + " audio tracks.");
      }
      if (videoTrack && params.clear_master_audio_before_video && params.master_audio_source_path && sequence.audioTracks && sequence.audioTracks.numTracks > 0) {
        var masterItems = findProjectItemsByPath(project.rootItem, params.master_audio_source_path, []);
        if (masterItems.length) removeProjectItemClips(sequence.audioTracks[0], masterItems[0].nodeId);
      }

      targetTrack = videoTrack || audioTrack;
      for (i = 0; targetTrack && targetTrack.clips && i < targetTrack.clips.numItems; i += 1) {
        clip = targetTrack.clips[i];
        if (clipMatches(clip, projectItem.nodeId, timelineStart)) {
          existingTrackClip = clip;
          break;
        }
      }
      var forceRePlace = params.force_re_place === true || params.force_replace === true;
      if (existingTrackClip && !forceRePlace) {
        if (needsScale && typeof existingTrackClip.setScaleToFrameSize === "function") {
          try { existingTrackClip.setScaleToFrameSize(); }
          catch (existingScaleError) { scaleWarning = "Existing mixed-resolution clip remains placed, but Set to Frame Size failed: " + errorMessage(existingScaleError); }
        } else if (needsScale) {
          scaleWarning = "Existing mixed-resolution clip remains placed, but this Premiere ExtendScript TrackItem does not expose setScaleToFrameSize().";
        }
        return { segment_id: segmentId, sequence_id: String(sequenceId), project_item_id: String(projectItem.nodeId || ""), timeline_start_seconds: timelineStart, track_label: videoTrack ? "V" + (videoTrackIndex + 1) : "A" + (audioTrackIndex + 1), confirmed: true, already_present: true, skipped_existing: true, scale_warning: scaleWarning };
      }
      if (forceRePlace) {
        removeMatchingClips(targetTrack, projectItem.nodeId, timelineStart);
        if (params.mute_embedded_audio && sequence.audioTracks) {
          for (i = 0; i < sequence.audioTracks.numTracks; i += 1) removeMatchingClips(sequence.audioTracks[i], projectItem.nodeId, timelineStart);
        }
      }
      if (params.mute_embedded_audio && sequence.audioTracks) {
        for (i = 0; i < sequence.audioTracks.numTracks; i += 1) previousAudioCounts[i] = matchingClipCount(sequence.audioTracks[i], projectItem.nodeId, timelineStart);
      }

      if (videoTrack) {
        videoTrack.insertClip(projectItem, makeTime(timelineStart), videoTrackIndex, audioTrackIndex);
        if (params.mute_embedded_audio) removeNewLinkedAudio(sequence, projectItem.nodeId, timelineStart, previousAudioCounts);
        targetTrack = videoTrack;
      } else {
        audioTrack.overwriteClip(projectItem, makeTime(timelineStart));
        targetTrack = audioTrack;
      }

      /* Confirm inserted clip exists on target track (or fallback to audio track for audio-only media). */
      for (i = 0; targetTrack && targetTrack.clips && i < targetTrack.clips.numItems; i += 1) {
        clip = targetTrack.clips[i];
        clipItem = clip ? clip.projectItem : null;
        clipStart = clip && clip.start ? clip.start.seconds : NaN;
        if (clipItem && String(clipItem.nodeId || "") === String(projectItem.nodeId || "") && isFinite(clipStart) && Math.abs(clipStart - timelineStart) < 0.05) {
          confirmed = true;
          break;
        }
      }
      if (!confirmed && audioTrack && targetTrack !== audioTrack) {
        for (i = 0; audioTrack.clips && i < audioTrack.clips.numItems; i += 1) {
          clip = audioTrack.clips[i];
          clipItem = clip ? clip.projectItem : null;
          clipStart = clip && clip.start ? clip.start.seconds : NaN;
          if (clipItem && String(clipItem.nodeId || "") === String(projectItem.nodeId || "") && isFinite(clipStart) && Math.abs(clipStart - timelineStart) < 0.05) {
            confirmed = true;
            break;
          }
        }
      }
      if (!confirmed) {
        throw new Error("Premiere executed insertClip but the expected timeline clip could not be confirmed.");
      }

      if (needsScale && !projectItemScaleApplied && clip && typeof clip.setScaleToFrameSize === "function") {
        try { clip.setScaleToFrameSize(); }
        catch (scaleError) { scaleWarning = "Mixed-resolution clip was placed, but Premiere could not apply Set to Frame Size: " + errorMessage(scaleError); }
      } else if (needsScale && !projectItemScaleApplied) {
        scaleWarning = "Mixed-resolution clip was placed, but this Premiere ExtendScript TrackItem does not expose setScaleToFrameSize(); apply Set to Frame Size to this clip manually.";
      }

      return {
        segment_id: segmentId,
        sequence_id: String(sequenceId),
        project_item_id: String(projectItem.nodeId || ""),
        timeline_start_seconds: timelineStart,
        source_in_seconds: sourceIn,
        source_out_seconds: sourceOut,
        track_label: videoTrack ? "V" + (videoTrackIndex + 1) : "A" + (audioTrackIndex + 1),
        video_track_index: videoTrack ? videoTrackIndex : null,
        audio_track_index: videoTrack ? null : audioTrackIndex,
        applied_sync_offset_seconds: Number(params.sync_offset_seconds || 0),
        warnings: params.sync_warning ? [String(params.sync_warning)] : [],
        scale_warning: scaleWarning,
        confirmed: true
      };
    }

    function exportSequenceDirect(params) {
      var project = getActiveProject(params.premiere_project_id);
      var sequence = findSequenceById(project, params.sequence_id);
      var outputPath = params.output_path;
      var presetPath = params.preset_path;
      var outputFile;
      var presetFile;
      var workAreaType = 0;
      var result;
      if (!sequence) {
        throw new Error("Export sequence no longer exists.");
      }
      if (typeof outputPath !== "string" || !outputPath) {
        throw new Error("Select an export output file in the CEP panel first.");
      }
      if (typeof presetPath !== "string" || !presetPath) {
        throw new Error("Select a Premiere export preset (.epr) in the CEP panel first.");
      }
      presetFile = new File(presetPath);
      if (!presetFile.exists) {
        throw new Error("Export preset file was not found: " + presetPath);
      }
      outputFile = new File(outputPath);
      if (outputFile.exists && outputFile.length > 0) {
        throw new Error("The selected export file already contains data. Select a new output file to prevent overwrite.");
      }
      if (app.encoder && typeof app.encoder.ENCODE_ENTIRE === "number") {
        workAreaType = app.encoder.ENCODE_ENTIRE;
      }
      result = sequence.exportAsMediaDirect(outputFile.fsName, presetFile.fsName, workAreaType);
      if (result === false || (typeof result === "string" && result !== "" && result !== "No Error")) {
        throw new Error("Premiere exportAsMediaDirect failed: " + String(result));
      }
      outputFile = new File(outputPath);
      if (!outputFile.exists || outputFile.length <= 0) {
        throw new Error("Premiere finished exportAsMediaDirect but the output file is missing or empty.");
      }
      return {
        output_path: outputFile.fsName,
        size_bytes: outputFile.length,
        sequence_id: String(params.sequence_id),
        confirmed: true
      };
    }

    function importSelectedFiles(params) {
      var project = getActiveProject(null);
      var paths = params.paths;
      var validPaths = [];
      var i;
      var file;
      var ok;
      if (!isArray(paths) || paths.length === 0) {
        return { imported: 0, paths: [] };
      }
      for (i = 0; i < paths.length; i += 1) {
        file = new File(paths[i]);
        if (!file.exists) throw new Error("Selected file does not exist: " + paths[i]);
        validPaths.push(file.fsName);
      }
      ok = project.importFiles(validPaths, true, project.rootItem, false);
      if (ok !== true) {
        throw new Error("Premiere did not confirm media import.");
      }
      return { imported: validPaths.length, paths: validPaths };
    }

    function pickFiles(params) {
      var prompt = params.prompt || "Select file";
      var filter = params.filter || "*.*";
      var multiple = Boolean(params.multiple);
      var selection = File.openDialog(prompt, filter, multiple);
      var result = [];
      var i;
      if (!selection) return { paths: [] };
      if (isArray(selection)) {
        for (i = 0; i < selection.length; i += 1) {
          result.push(selection[i].fsName);
        }
      } else {
        result.push(selection.fsName);
      }
      return { paths: result };
    }

    function pickSaveFile(params) {
      var prompt = params.prompt || "Save export file";
      var filter = params.filter || "MP4:*.mp4;MOV:*.mov";
      var file = File.saveDialog(prompt, filter);
      return { path: file ? file.fsName : "" };
    }

    function dispatch(action, payloadJson) {
      var params;
      var data;
      try {
        params = payloadJson ? jsonParse(payloadJson) : {};
        if (action === "inspect") data = inspect(params);
        else if (action === "project_info") data = { project: inspect(params).project };
        else if (action === "sequence_list") {
          data = inspect(params);
          data = { project_id: data.project.id, sequences: data.sequences };
        }
        else if (action === "media_import") data = mediaImport(params);
        else if (action === "sequence_create") data = sequenceCreate(params);
        else if (action === "clip_place") data = clipPlace(params);
        else if (action === "export") data = exportSequenceDirect(params);
        else if (action === "import_selected_files") data = importSelectedFiles(params);
        else if (action === "pick_files") data = pickFiles(params);
        else if (action === "pick_save_file") data = pickSaveFile(params);
        else throw new Error("Unsupported ExtendScript action: " + String(action));
        return jsonStringify({ ok: true, data: data });
      } catch (err) {
        return jsonStringify({ ok: false, error: errorMessage(err) });
      }
    }

    return {
      dispatch: dispatch
    };
  })();
}
