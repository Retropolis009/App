import { memo, useEffect, useState } from "react";
import { actionableError, type Asset, type ExecutionJob, type ProjectSync } from "../types";
import { ErrorNotice } from "./ErrorNotice";

type SyncClip = ProjectSync["clips"][number] & { filename: string; offset_seconds: number | null };
type SyncResult = ProjectSync & { clips: SyncClip[]; warning: string };

export const SyncPanel = memo(function SyncPanel({ projectId, assets, onResultChange, onSyncComplete, onRoughCutQueued }: { projectId: string; assets: Asset[]; onResultChange?: (value: ProjectSync) => void; onSyncComplete?: () => void; onRoughCutQueued?: (job: ExecutionJob) => void }) {
  const audioAssets = assets.filter((asset) => Boolean(asset.metadata?.has_audio));
  const cameras = assets.filter((asset) => asset.media_kind === "video");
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
  const [tightenPauses, setTightenPauses] = useState(false);
  const [pausePadding, setPausePadding] = useState("0.2");
  useEffect(() => {
    let active = true;
    setResult(null); setMaster("");
    if (projectId) void window.electronApi.mediaRequest<SyncResult | null>(`/media/projects/${projectId}/sync`).then((value) => { if (active && value) { setResult(value); setMaster(value.master_asset_id); onResultChange?.(value); } }).catch(() => undefined);
    return () => { active = false; };
  }, [projectId, onResultChange]);

  const run = async () => {
    setBusy(true); setError("");
    try {
      const value = await window.electronApi.mediaRequest<SyncResult>(`/media/projects/${projectId}/sync`, "POST", { asset_ids: assets.map((asset) => asset.id), master_asset_id: master || undefined });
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
  if (assets.length < 2) return null;
  const warningClips = (result?.clips ?? []).filter((clip) => clip.manual_review_required || clip.confidence < 0.55 || clip.drift_warning || clip.sample_rate_warning || clip.vfr_warning);
  return <section className="sync-panel">
    <header><div><p className="eyebrow">LOCAL · MULTI-CAMERA SYNC</p><h3>Audio alignment</h3><p className="section-help">Analyze matching audio locally. Review low-confidence offsets before editing.</p></div><button type="button" className="sync-run-button" onClick={() => void run()} disabled={busy || audioAssets.length < 1}>{busy && <span className="inline-spinner" aria-hidden="true" />}{busy ? "Analyzing sync…" : "Analyze sync"}</button></header>
    {error && <ErrorNotice message={error} compact />}
    {result && !error && <p className="callout success action-outcome" role="status">Sync complete · {result.clips.length} sources mapped to {assets.find((asset) => asset.id === result.master_asset_id)?.filename ?? "master audio"}.</p>}
    <label className="sync-master">Master audio<select value={master} onChange={(event) => setMaster(event.target.value)}><option value="">Auto-pick cleanest available source</option>{audioAssets.map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}{asset.media_kind === "audio" ? " · external audio" : ""}</option>)}</select></label>
    {result && <><p className="section-help">Master: {assets.find((asset) => asset.id === result.master_asset_id)?.filename}. Offsets map to the master clock.</p><div className="sync-results">{result.clips.map((clip) => <article key={clip.asset_id}><div><strong>{clip.filename}</strong><small>{clip.manual_override ? "Manual override" : clip.manual_review_required ? "Review required" : "Matched"} · confidence {(clip.confidence * 100).toFixed(0)}%</small></div><output>{clip.offset_seconds == null ? "No match" : `${clip.offset_seconds >= 0 ? "+" : ""}${clip.offset_ms?.toFixed(1)} ms`}</output>{clip.drift_ms_per_hour !== undefined && <small className={clip.drift_warning ? "sync-warning" : ""}>{clip.drift_ms_per_hour.toFixed(1)} ms/hour drift</small>}<div className="sync-badges">{clip.sample_rate_warning && <span className="sync-warning-badge">Not 48 kHz</span>}{clip.vfr_warning && <span className="sync-warning-badge">VFR</span>}</div><label className="sync-override">Offset (seconds)<input type="number" step="0.001" value={drafts[clip.asset_id] ?? clip.offset_seconds ?? 0} onChange={(event) => setDrafts((current) => ({ ...current, [clip.asset_id]: event.target.value }))} /></label><button type="button" className="tiny secondary" onClick={() => void override(clip.asset_id, Number(drafts[clip.asset_id] ?? clip.offset_seconds ?? 0))} disabled={savingAssetId === clip.asset_id}>{savingAssetId === clip.asset_id ? "Saving…" : "Save offset"}</button></article>)}</div><details className="quiet-details"><summary>Warnings / details ({Math.max(1, warningClips.length)})</summary><p>{result.warning}</p>{warningClips.filter((clip) => !clip.sample_rate_warning).map((clip) => <p key={clip.asset_id}>{clip.filename}: {clip.manual_review_required || clip.confidence < 0.55 ? `review confidence ${(clip.confidence * 100).toFixed(0)}%` : ""}{clip.drift_warning ? ` · clock drift ${clip.drift_ms_per_hour?.toFixed(1) ?? "?"} ms/hour` : ""}{clip.vfr_warning ? " · variable frame rate" : ""}</p>)}</details></>}
    {cameras.length > 0 && <div className="podcast-switch"><h3>Offline camera switch</h3><p className="section-help">Assign cameras to speakers. Continuous synced camera layers sit below the switched program track; crosstalk and long pauses use WIDE.</p>{cameras.map((camera) => <label className="sync-master" key={camera.id}>{camera.filename}<select value={roles[camera.id] ?? "UNASSIGNED"} onChange={(event) => setRoles((current) => ({ ...current, [camera.id]: event.target.value }))}><option value="UNASSIGNED">Unassigned</option><option value="SPEAKER_00">Speaker 00</option><option value="SPEAKER_01">Speaker 01</option><option value="WIDE">Wide shot</option></select></label>)}<label><input type="checkbox" checked={tightenPauses} onChange={(event) => setTightenPauses(event.target.checked)} /> Tighten detected silences on video and A1</label>{tightenPauses && <label className="sync-override">Keep padding on each side (seconds)<input type="number" min="0" max="1" step="0.05" value={pausePadding} onChange={(event) => setPausePadding(event.target.value)} /></label>}<button type="button" onClick={() => void makeRoughCut()} disabled={cutBusy}>{cutBusy && <span className="inline-spinner" aria-hidden="true" />}{cutBusy ? "Building rough cut…" : "Build & conform rough cut"}</button>{cutStatus && (cutFailed ? <ErrorNotice message={cutStatus} compact /> : <p className="callout success action-outcome" role="status">{cutStatus}</p>)}</div>}
  </section>;
});
