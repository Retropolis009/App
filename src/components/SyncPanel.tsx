import { memo, useEffect, useRef, useState } from "react";
import { actionableError, type Asset, type ExecutionJob, type ProjectSync } from "../types";
import { ErrorNotice } from "./ErrorNotice";

type SyncClip = ProjectSync["clips"][number] & { filename: string; offset_seconds: number | null; drift_ppm?: number | null; drift_ms_per_hour?: number | null; drift_invalid?: boolean; reason?: string | null; normalized_audio_path?: string | null; normalization_applied?: boolean; vfr_warning?: boolean; drift_warning?: boolean; drift_corrected_audio_path?: string | null };
type SyncResult = Omit<ProjectSync, "clips"> & { clips: SyncClip[]; warning: string };

export const SyncPanel = memo(function SyncPanel({ projectId, assets, speakerIds = [], tightenPauses, onTightenPausesChange, onResultChange, onSyncComplete, onRoughCutQueued }: { projectId: string; assets: Asset[]; speakerIds?: string[]; tightenPauses: boolean; onTightenPausesChange: (value: boolean) => void; onResultChange?: (value: ProjectSync | null) => void; onSyncComplete?: () => void; onRoughCutQueued?: (job: ExecutionJob) => void }) {
  const audioAssets = assets.filter((asset) => Boolean(asset.metadata?.has_audio));
  const cameras = assets.filter((asset) => asset.media_kind === "video");
  const detectedSpeakerIds = [...new Set(speakerIds.filter((speaker) => /^SPEAKER_\d+$/.test(speaker)))].sort();
  const [master, setMaster] = useState("");
  const [result, setResult] = useState<SyncResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [savingAssetId, setSavingAssetId] = useState("");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [roles, setRoles] = useState<Record<string, string>>({});
  const [cutStatus, setCutStatus] = useState("");
  const [cutFailed, setCutFailed] = useState(false);
  const [cutBusy, setCutBusy] = useState(false);
  const [pausePadding, setPausePadding] = useState("0.2");
  const [correctDrift, setCorrectDrift] = useState(false);
  const previousProjectId = useRef(projectId);
  const assetSignature = assets.map((asset) => asset.id).sort().join("|");
  const currentAssetIds = new Set(assets.map((asset) => asset.id));
  useEffect(() => {
    let active = true;
    const sameProject = previousProjectId.current === projectId;
    previousProjectId.current = projectId;
    const validAudioIds = new Set(assets.filter((asset) => Boolean(asset.metadata?.has_audio)).map((asset) => asset.id));
    setResult(null); setError(""); setDrafts({});
    setRoles((current) => sameProject ? Object.fromEntries(Object.entries(current).filter(([assetId]) => assets.some((asset) => asset.id === assetId && asset.media_kind === "video"))) : {});
    setMaster((current) => sameProject && validAudioIds.has(current) ? current : "");
    if (projectId) void window.electronApi.mediaRequest<SyncResult | null>(`/media/projects/${projectId}/sync`).then((value) => {
      if (!active) return;
      const valid = value && validAudioIds.has(value.master_asset_id) ? { ...value, clips: value.clips.filter((clip) => currentAssetIds.has(clip.asset_id)) } : null;
      setResult(valid);
      setMaster((current) => current && validAudioIds.has(current) ? current : valid?.master_asset_id ?? "");
      onResultChange?.(valid);
    }).catch(() => { if (active) { setResult(null); setMaster(""); onResultChange?.(null); } });
    return () => { active = false; };
  }, [projectId, assetSignature]);

  const run = async () => {
    setBusy(true); setError("");
    try {
      const selectedMasterId = audioAssets.some((asset) => asset.id === master) ? master : undefined;
      const assetIds = [...new Set([...assets.map((asset) => asset.id), ...(selectedMasterId ? [selectedMasterId] : [])])];
      const value = await window.electronApi.mediaRequest<SyncResult>(`/media/projects/${projectId}/sync`, "POST", { asset_ids: assetIds, master_asset_id: selectedMasterId, correct_drift: correctDrift });
      setResult(value); setMaster(value.master_asset_id); onResultChange?.(value);
      onSyncComplete?.();
    } catch (err) { setError(actionableError(err, "Analyze sync")); }
    finally { setBusy(false); }
  };
  const override = async (assetId: string, offset: number) => {
    setSavingAssetId(assetId); setError("");
    try { const value = await window.electronApi.mediaRequest<SyncResult>(`/media/projects/${projectId}/sync/override`, "POST", { asset_id: assetId, offset_seconds: offset }); setResult(value); onResultChange?.(value); }
    catch (err) { setError(actionableError(err, "Save sync offset")); }
    finally { setSavingAssetId(""); }
  };
  const makeRoughCut = async () => {
    const masterAudio = assets.find((asset) => asset.id === master) ?? audioAssets.find((asset) => asset.media_kind === "audio") ?? audioAssets[0];
    if (!masterAudio) { setCutFailed(true); setCutStatus("Import a clean master audio recording first."); return; }
    setCutBusy(true); setCutStatus(""); setCutFailed(false);
    try {
      const response = await window.electronApi.mediaRequest<{ execution_report: { clips_planned: number }; job: ExecutionJob }>(`/editing-engine/projects/${projectId}/podcast-rough-cut`, "POST", { master_audio_asset_id: masterAudio.id, camera_roles: Object.fromEntries(cameras.map((asset) => [asset.id, roles[asset.id] ?? "UNASSIGNED"])), minimum_shot_seconds: 2.5, hold_seconds: 0.8, pause_wide_seconds: 2, tighten_pauses: tightenPauses, pause_padding_seconds: Number(pausePadding) });
      setCutStatus(`Queued ${response.execution_report.clips_planned} camera shots for Premiere.`);
      onRoughCutQueued?.(response.job);
    } catch (err) { setCutFailed(true); setCutStatus(actionableError(err, "Build & conform rough cut")); }
    finally { setCutBusy(false); }
  };
  const assignCamera = (role: string, cameraId: string) => setRoles((current) => {
    const next = { ...current };
    for (const camera of cameras) if (next[camera.id] === role) next[camera.id] = "UNASSIGNED";
    if (cameraId) next[cameraId] = role;
    return next;
  });
  if (assets.length < 2) return null;
  const visibleResult = result && currentAssetIds.has(result.master_asset_id) ? { ...result, clips: result.clips.filter((clip) => currentAssetIds.has(clip.asset_id)) } : null;
  const warningClips = (visibleResult?.clips ?? []).filter((clip) => clip.manual_review_required || clip.confidence < 0.55 || clip.drift_warning || clip.sample_rate_warning || clip.vfr_warning);
  return <section className="sync-panel">
    <header><div><p className="eyebrow">LOCAL · MULTI-CAMERA SYNC</p><h3>Audio alignment</h3><p className="section-help">Analyze matching audio locally. Review low-confidence offsets before editing.</p></div><button type="button" className="sync-run-button" onClick={() => void run()} disabled={busy || audioAssets.length < 1}>{busy && <span className="inline-spinner" aria-hidden="true" />}{busy ? "Analyzing sync…" : "Analyze sync"}</button></header>
    {error && <ErrorNotice message={error} compact />}
    {visibleResult && !error && <p className="callout success action-outcome" role="status">Sync complete · {visibleResult.clips.length} sources mapped to {assets.find((asset) => asset.id === visibleResult.master_asset_id)?.filename ?? "master audio"}.</p>}
    <label className="sync-master">Master audio<select value={master} onChange={(event) => setMaster(event.target.value)}><option value="">Auto-pick cleanest available source</option>{audioAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}{asset.media_kind === "audio" ? " · external audio" : ""}</option>)}</select></label>
    <label className="checkbox-label sync-drift-option"><input type="checkbox" checked={correctDrift} onChange={(event) => setCorrectDrift(event.target.checked)} />Create a separate drift-corrected 48 kHz WAV when drift exceeds 50 ppm</label>
    {visibleResult && <details className="sync-normalization-details"><summary>48 kHz normalization and drift details</summary><p>Sync uses cached 48 kHz PCM audio copies. Original recordings are never changed.</p>{visibleResult.clips.filter((clip) => clip.drift_warning || clip.normalization_applied || clip.drift_invalid).map((clip) => <p key={clip.asset_id}><strong>{clip.filename}:</strong> {clip.normalization_applied ? "Normalized copy used for sync. " : ""}{clip.drift_invalid ? (clip.reason || "Could not reliably match audio — check that both files are from the same take, or use embedded video audio.") : clip.drift_warning ? `Clock drift ${clip.drift_ppm?.toFixed(2) ?? "?"} ppm (${clip.drift_ms_per_hour?.toFixed(1) ?? "?"} ms/hour). ` : ""}{clip.drift_corrected_audio_path ? "A separate drift-corrected WAV was cached; the original was not modified." : clip.drift_warning && !clip.drift_invalid && correctDrift ? "The selected correction option applies on the next sync analysis." : ""}</p>)}</details>}
        {visibleResult && <>
      <p className="section-help">Master: {assets.find((asset) => asset.id === visibleResult.master_asset_id)?.filename ?? "master audio"}. Offsets map to the master clock.</p>
      <div className="sync-results">
        {visibleResult.clips.map((clip) => <article key={clip.asset_id}>
          <div><strong>{clip.filename}</strong><small>{clip.manual_override ? "Manual override" : clip.manual_review_required ? "Review required" : "Matched"} · confidence {(clip.confidence * 100).toFixed(0)}%</small></div>
          <output>{clip.offset_seconds == null ? "No match" : `${clip.offset_seconds >= 0 ? "+" : ""}${clip.offset_ms?.toFixed(1)} ms`}</output>
          <label className="sync-override">Offset (seconds)<input type="number" step="0.001" value={drafts[clip.asset_id] ?? clip.offset_seconds ?? 0} onChange={(event) => setDrafts((current) => ({ ...current, [clip.asset_id]: event.target.value }))} /></label>
          <button type="button" className="tiny secondary" onClick={() => void override(clip.asset_id, Number(drafts[clip.asset_id] ?? clip.offset_seconds ?? 0))} disabled={savingAssetId === clip.asset_id}>{savingAssetId === clip.asset_id ? "Saving…" : "Save offset"}</button>
        </article>)}
      </div>
      <details className="quiet-details"><summary>Warnings / details ({warningClips.length})</summary><p>{visibleResult.warning}</p>{warningClips.map((clip) => <p key={clip.asset_id}>{clip.filename}: {clip.drift_invalid ? (clip.reason || "Could not reliably match audio — check that both files are from the same take, or use embedded video audio.") : `${clip.manual_review_required || clip.confidence < 0.55 ? `review confidence ${(clip.confidence * 100).toFixed(0)}%` : ""}${clip.drift_warning && clip.drift_ms_per_hour != null ? ` · clock drift ${clip.drift_ms_per_hour.toFixed(1)} ms/hour` : ""}`}{clip.sample_rate_warning ? " · source audio was normalized to 48 kHz" : ""}{clip.vfr_warning ? " · variable frame rate" : ""}</p>)}</details>
    </>}
    {cameras.length > 0 && <div className="podcast-switch"><h3>Speaker-to-camera assignments</h3><p className="section-help">Choose which camera covers each detected speaker. Use Wide for group shots and moments between speakers.</p>{detectedSpeakerIds.map((role, index) => { const assigned = cameras.find((camera) => roles[camera.id] === role)?.id ?? ""; return <label className="sync-master" key={role}>Speaker {index + 1}<select value={assigned} onChange={(event) => assignCamera(role, event.target.value)}><option value="">Choose a camera</option>{cameras.map((camera) => <option key={camera.id} value={camera.id}>{camera.filename}</option>)}</select></label>; })}<label className="sync-master" key="WIDE">Wide shot<select value={cameras.find((camera) => roles[camera.id] === "WIDE")?.id ?? ""} onChange={(event) => assignCamera("WIDE", event.target.value)}><option value="">Choose a camera</option>{cameras.map((camera) => <option key={camera.id} value={camera.id}>{camera.filename}</option>)}</select></label>{detectedSpeakerIds.length === 0 && <p className="section-help">No speaker labels are available yet. Assign Wide shot to use a safe full-cut camera.</p>}<label className="sync-tighten-toggle"><input type="checkbox" checked={tightenPauses} onChange={(event) => onTightenPausesChange(event.target.checked)} /> Tighten detected silences on video and A1</label>{tightenPauses && <label className="sync-override">Keep padding on each side (seconds)<input type="number" min="0" max="1" step="0.05" value={pausePadding} onChange={(event) => setPausePadding(event.target.value)} /></label>}<button type="button" onClick={() => void makeRoughCut()} disabled={cutBusy}>{cutBusy && <span className="inline-spinner" aria-hidden="true" />}{cutBusy ? "Building rough cut…" : "Build & conform rough cut"}</button>{cutStatus && (cutFailed ? <ErrorNotice message={cutStatus} compact /> : <p className="callout success action-outcome" role="status">{cutStatus}</p>)}</div>}
  </section>;
});
