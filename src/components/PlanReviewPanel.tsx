import { useRef, useState } from "react";
import type {
  Asset,
  EditingPlanConfig,
  EditingRequest,
  ExecutionJob,
  ProjectSync,
  PlanRevision,
  PremiereProjectLink,
  QualityIssue,
  QualityReport,
} from "../types";
import { timecode } from "../types";
import { ErrorNotice } from "./ErrorNotice";
import type { EditingEngineStatus } from "../../electron/shared/types";

type PlanReviewPanelProps = {
  editingRequests: EditingRequest[];
  selectedEditingRequestId: string;
  onSelectEditingRequest: (id: string) => void;
  selectedEditingRequest: EditingRequest | undefined;
  onEditPrompt: () => void;
  onNavigateToStep3: () => void;
  onNavigateToStep4: () => void;
  selectedPlanRevision: PlanRevision | null;
  latestPlanRevision: PlanRevision | null;
  viewRevisionId: string;
  onViewRevision: (id: string) => void;
  compareRevisionId: string;
  onCompareRevision: (id: string) => void;
  compareRevision: PlanRevision | null;
  assets: Asset[];
  engine: EditingEngineStatus;
  premiereProjectLink: PremiereProjectLink;
  executionJobs: ExecutionJob[];
  qualityReports: QualityReport[];
  qualityRevisionText: Record<string, string>;
  onQualityRevisionTextChange: (reportId: string, value: string) => void;
  qualityIssueSelection: Record<string, string[]>;
  onToggleQualityIssue: (reportId: string, key: string, checked: boolean) => void;
  revisionInstruction: string;
  onRevisionInstructionChange: (value: string) => void;
  onReviseEditingPlan: () => void;
  editingPlanConfig: EditingPlanConfig | null;
  onApprovePlan: (revisionId: string) => void;
  onLinkPremiereProject: () => void;
  onExecutePlan: (revisionId: string, introAssetId?: string, outroAssetId?: string) => void;
  onAutoRender: (revisionId: string, settings: { brand_theme: "the_pod_studio" | "the_audio_studio"; caption_preset: "off" | "editorial_mixed" | "bold_condensed" | "clean_minimal" | "handwritten_accent" | "brand_pill"; hook_text: string; music_mode: "none" | "duck" | "overlay"; music_path: string | null; normalize_audio: boolean; lut_path: string | null; logo_path: string | null; intro_path: string | null; outro_path: string | null; punch_in_zooms: boolean; show_waveform: boolean; sfx_path: string | null }) => Promise<{ output_path: string; duration_s: number; warnings: string[] }>;
  executionError: string;
  executionBusy?: boolean;
  executionCooldownSeconds?: number;
  executionSummary?: string;
  onClearExecutionHistory?: () => void;
  clearingHistory?: boolean;
  historyFeedback?: string;
  syncResult?: ProjectSync | null;
  targetSequenceId?: string;
  onTargetSequenceChange?: (id: string) => void;
  forceRePlace?: boolean;
  onForceRePlaceChange?: (value: boolean) => void;
  onCancelExecution: (jobId: string) => void;
  onReviewExport: (reportId: string) => void;
  onApproveQuality: (reportId: string) => void;
  onDeliverQuality: (reportId: string) => void;
  onRequestQualityRevision: (report: QualityReport) => void;
};

export function PlanReviewPanel({
  editingRequests, selectedEditingRequestId, onSelectEditingRequest, selectedEditingRequest, onEditPrompt, onNavigateToStep3, onNavigateToStep4,
  selectedPlanRevision, latestPlanRevision, onViewRevision, compareRevisionId, onCompareRevision, compareRevision,
  assets, engine, premiereProjectLink, executionJobs, qualityReports, qualityRevisionText,
  onQualityRevisionTextChange, qualityIssueSelection, onToggleQualityIssue, revisionInstruction,
  onRevisionInstructionChange, onReviseEditingPlan, editingPlanConfig, onApprovePlan, onLinkPremiereProject,
  onExecutePlan, onAutoRender, executionError, executionBusy = false, executionCooldownSeconds = 0, executionSummary = "",
  onClearExecutionHistory = () => undefined, clearingHistory = false, historyFeedback = "", syncResult = null,
  targetSequenceId = "", onTargetSequenceChange = () => undefined, forceRePlace = false,
  onForceRePlaceChange = () => undefined, onCancelExecution, onReviewExport, onApproveQuality,
  onDeliverQuality, onRequestQualityRevision,
}: PlanReviewPanelProps) {
  const [introClipAssetId, setIntroClipAssetId] = useState("");
  const [outroClipAssetId, setOutroClipAssetId] = useState("");
  const [brandTheme, setBrandTheme] = useState<"the_pod_studio" | "the_audio_studio">("the_pod_studio");
  const [captionPreset, setCaptionPreset] = useState<"off" | "editorial_mixed" | "bold_condensed" | "clean_minimal" | "handwritten_accent" | "brand_pill">("off");
  const [hookText, setHookText] = useState("");
  const [punchInZooms, setPunchInZooms] = useState(false);
  const [showWaveform, setShowWaveform] = useState(false);
  const [musicMode, setMusicMode] = useState<"none" | "duck" | "overlay">("none");
  const [musicPath, setMusicPath] = useState("");
  const [normalizeAudio, setNormalizeAudio] = useState(true);
  const [lutPath, setLutPath] = useState("");
  const [logoPath, setLogoPath] = useState("");
  const [introPath, setIntroPath] = useState("");
  const [outroPath, setOutroPath] = useState("");
  const [sfxPath, setSfxPath] = useState("");
  const [renderBusy, setRenderBusy] = useState(false);
  const renderLock = useRef(false);
  const [renderError, setRenderError] = useState("");
  const [renderResult, setRenderResult] = useState<{ output_path: string; duration_s: number; warnings: string[] } | null>(null);
  const plan = selectedPlanRevision?.plan ?? null;
  const assetName = (id: string) => assets.find((asset) => asset.id === id)?.filename ?? id;
  const selectedSequenceId = targetSequenceId || engine.active_sequence_id || "";
  const targetSequence = engine.sequences?.find((sequence) => sequence.id === selectedSequenceId);
  const canAutoCreateSequence = !targetSequenceId && !engine.active_sequence_id && Boolean(engine.capabilities?.includes("sequence_create"));
  const videoSources = (plan?.source_asset_ids ?? []).filter((id) => assets.find((asset) => asset.id === id)?.media_kind === "video");
  const requiredVideoTracks = plan?.plan_title === "Offline podcast rough cut"
    ? Math.max(2, new Set(videoSources).size + 1)
    : Math.max(1, new Set(videoSources).size || 1);
  const enoughVideoTracks = canAutoCreateSequence || Boolean(targetSequence && (targetSequence.videoTracks ?? 0) >= requiredVideoTracks);
  const masterSyncReady = Boolean(syncResult && assets.find((asset) => asset.id === syncResult.master_asset_id)?.media_kind === "audio" && syncResult.clips.some((clip) => clip.asset_id === syncResult.master_asset_id && !clip.manual_review_required));
  const requiredAudioTracks = masterSyncReady && videoSources.length > 0 ? 2 : 0;
  const enoughAudioTracks = canAutoCreateSequence || requiredAudioTracks === 0 || Boolean(targetSequence && (targetSequence.audioTracks ?? 0) >= requiredAudioTracks);
  const executionSourceIds = [...(plan?.source_asset_ids ?? []), introClipAssetId, outroClipAssetId].filter(Boolean);
  const sourcesAuthorized = executionSourceIds.every((id) => {
    const asset = assets.find((item) => item.id === id);
    return Boolean(asset && (engine.authorized_media_paths ?? []).some((path) => path.replace(/\\/g, "/").toLowerCase() === asset.original_path.replace(/\\/g, "/").toLowerCase()));
  });
  const requiredCapabilitiesReady = ["media_import", "clip_place"].every((capability) => engine.capabilities?.includes(capability));
  const projectLinked = Boolean(engine.project_guid && premiereProjectLink?.premiere_project_guid === engine.project_guid);
  const syncNeedsReview = !syncResult || syncResult.clips.some((clip) => clip.manual_review_required || clip.confidence < 0.55 || clip.drift_warning);
  const executionBlocked = !engine.connected || !engine.project_guid || !projectLinked || !enoughVideoTracks || !enoughAudioTracks || !sourcesAuthorized || !requiredCapabilitiesReady;
  const isApproved = selectedPlanRevision?.approval_status === "approved";
  const canApprove = selectedPlanRevision?.status === "completed" && Boolean(selectedPlanRevision.validation?.valid) && !isApproved;
  const latestRun = executionJobs[0];
  const successfulSteps = latestRun?.operations.filter((operation) => operation.status === "succeeded").length ?? 0;
  const runMessage = latestRun
    ? latestRun.status === "completed"
      ? `Done — placed ${latestRun.operations.filter((operation) => operation.kind === "clip_place" && operation.status === "succeeded").length} clips on ${targetSequence?.name ?? engine.active_sequence_name ?? "the selected sequence"} (${successfulSteps} steps completed).`
      : latestRun.status === "failed"
        ? latestRun.error ?? "Premiere could not complete this run."
        : latestRun.status === "cancelled"
          ? "Premiere run cancelled."
          : `Premiere is ${latestRun.status.replaceAll("_", " ")}…`
    : executionError || executionSummary;
  const runFailed = Boolean(latestRun?.status === "failed" || (!latestRun && executionError));
  const olderRequests = editingRequests.filter((request) => request.id !== (selectedEditingRequest?.id ?? selectedEditingRequestId));

  const pickRenderPath = async (kind: "audio" | "music-folder" | "lut" | "logo" | "video", setter: (path: string) => void) => {
    const selected = await window.electronApi.selectRenderPath(kind);
    if (selected) setter(selected);
  };
  const runAutoRender = async () => {
    if (!selectedPlanRevision || renderLock.current) return;
    renderLock.current = true;
    setRenderBusy(true);
    setRenderError("");
    setRenderResult(null);
    try {
      const result = await onAutoRender(selectedPlanRevision.id, { brand_theme: brandTheme, caption_preset: captionPreset, hook_text: hookText, music_mode: musicMode, music_path: musicPath || null, normalize_audio: normalizeAudio, lut_path: lutPath || null, logo_path: logoPath || null, intro_path: introPath || null, outro_path: outroPath || null, punch_in_zooms: punchInZooms, show_waveform: showWaveform, sfx_path: sfxPath || null });
      setRenderResult(result);
    } catch (error) {
      setRenderError(error instanceof Error ? error.message : "The local MP4 render failed.");
    } finally {
      renderLock.current = false;
      setRenderBusy(false);
    }
  };

  return (
    <div className="plan-review-wrapper">
      {selectedEditingRequest && <>
        <section className="review-ready-card" aria-labelledby="review-ready-heading">
          <div className="review-ready-top">
            <div className="review-ready-prompt">
              <p className="eyebrow">PREMIERE PLAN</p>
              <h2 id="review-ready-heading">Ready to edit</h2>
              <p className="editing-original-request">{selectedEditingRequest.natural_language}</p>
            </div>
            <button type="button" className="tiny secondary" onClick={onEditPrompt}>Edit in Step 3</button>
          </div>
          {plan && <div className="review-summary-row" aria-label="Plan summary">
            <span><small>Target length</small><strong>{plan.interpretation.target_duration_seconds.toFixed(0)} sec</strong></span>
            <span><small>Aspect ratio</small><strong>{plan.interpretation.aspect_ratio}</strong></span>
            <span><small>Source clips</small><strong>{new Set(plan.segments.map((segment) => segment.source_asset_id)).size}</strong></span>
            <span><small>Planned cuts</small><strong>{plan.segments.length}</strong></span>
          </div>}
          {plan && plan.segments.length >= 2 && <div className="review-inline-timeline" aria-label="Visual edit timeline">{plan.segments.map((segment, index) => <span key={segment.segment_id} className={`timeline-block ${segment.operation_class}`} style={{ flex: Math.max(1, segment.timeline_end_seconds - segment.timeline_start_seconds) }} title={`${index + 1}. ${segment.purpose}`}><i>{index + 1}</i></span>)}</div>}
          <div className="review-ready-footer">
            <span className={`review-plan-badge ${selectedPlanRevision?.status === "failed" ? "bad" : isApproved ? "ready" : selectedPlanRevision?.status === "completed" ? "review" : "pending"}`}>
              {selectedPlanRevision?.status === "failed" ? "Plan needs attention" : isApproved ? "Approved to run" : selectedPlanRevision?.status === "completed" ? "Ready for approval" : selectedPlanRevision?.status === "processing" || selectedPlanRevision?.status === "queued" ? "Generating plan" : "Plan status unavailable"}
            </span>
            {canApprove && <button type="button" className="tiny secondary" onClick={() => onApprovePlan(selectedPlanRevision!.id)}>Approve plan</button>}
            {selectedPlanRevision?.error && <span className="review-inline-error">{selectedPlanRevision.error}</span>}
          </div>
        </section>

        <section className="review-action-card" aria-label="Premiere actions">
          <div className="review-action-top">
            <div className="review-preflight-pills" aria-label="Pre-flight status">
              <span className={`status-pill ${engine.connected && requiredCapabilitiesReady ? "ok" : "bad"}`}>CEP</span>
              <span className={`status-pill ${projectLinked ? "ok" : "bad"}`}>Project</span>
              <span className={`status-pill ${enoughVideoTracks && enoughAudioTracks ? "ok" : "bad"}`}>Sequence</span>
              <span className={`status-pill ${sourcesAuthorized ? "ok" : "bad"}`}>Authorized</span>
              <span className={`status-pill ${syncNeedsReview ? "warn" : "ok"}`}>Sync</span>
            </div>
            <span className={`review-linked ${projectLinked ? "linked" : "unlinked"}`}>
              {projectLinked ? `Linked: ${premiereProjectLink?.premiere_project_name}` : "Project not linked"}
            </span>
          </div>
          <div className="review-action-bottom">
            {!projectLinked && engine.connected && <button type="button" className="tiny secondary" onClick={onLinkPremiereProject}>Link active project</button>}
            <button type="button" className="execute-plan-button" onClick={() => selectedPlanRevision && onExecutePlan(selectedPlanRevision.id, introClipAssetId || undefined, outroClipAssetId || undefined)} disabled={!selectedPlanRevision || !isApproved || executionBusy || executionBlocked || executionCooldownSeconds > 0}>
              {executionBusy && <span className="inline-spinner" aria-hidden="true" />}
              {executionBusy ? "Starting Premiere…" : executionCooldownSeconds > 0 ? `Ready in ${executionCooldownSeconds}s…` : "Run in Premiere"}
            </button>
            <button type="button" className="secondary auto-render-button" onClick={() => void runAutoRender()} disabled={!selectedPlanRevision || !isApproved || renderBusy}>
              {renderBusy && <span className="inline-spinner" aria-hidden="true" />}{renderBusy ? "Rendering Reel…" : "Auto-Render Reel MP4"}
            </button>
          </div>
          <details className="auto-render-options">
            <summary>Reel Finishing Options</summary>
            <div className="auto-render-controls">
              <label className="editing-label">Brand theme<select value={brandTheme} onChange={(event) => setBrandTheme(event.target.value as "the_pod_studio" | "the_audio_studio")}><option value="the_pod_studio">The Pod Studio</option><option value="the_audio_studio">The Audio Studio</option></select></label>
              <label className="editing-label">Caption style<select value={captionPreset} onChange={(event) => setCaptionPreset(event.target.value as typeof captionPreset)}><option value="off">Off</option><option value="editorial_mixed">Editorial mixed</option><option value="bold_condensed">Bold condensed</option><option value="clean_minimal">Clean minimal</option><option value="handwritten_accent">Handwritten accent</option><option value="brand_pill">Brand pill</option></select></label>
              <label className="editing-label">English hook banner<input type="text" maxLength={180} value={hookText} onChange={(event) => setHookText(event.target.value)} placeholder="Optional hook for the first 3 seconds" /></label>
              <label className="checkbox-label"><input type="checkbox" checked={normalizeAudio} onChange={(event) => setNormalizeAudio(event.target.checked)} />Normalize audio (-14 LUFS)</label>
              <label className="checkbox-label"><input type="checkbox" checked={punchInZooms} onChange={(event) => setPunchInZooms(event.target.checked)} />Subtle punch-in zooms</label>
              <label className="checkbox-label"><input type="checkbox" checked={showWaveform} onChange={(event) => setShowWaveform(event.target.checked)} />Show waveform strip (Audio Studio)</label>
              <label className="editing-label">Music mode<select value={musicMode} onChange={(event) => setMusicMode(event.target.value as "none" | "duck" | "overlay")}><option value="none">No music</option><option value="duck">Background bed (auto-duck)</option><option value="overlay">Full music overlay</option></select></label>
              {musicMode !== "none" && <div className="auto-render-file-row"><span title={musicPath}>{musicPath ? musicPath.split(/[\\/]/).at(-1) : "Choose audio or a studio music folder"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("audio", setMusicPath)}>Choose audio</button><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("music-folder", setMusicPath)}>Choose folder</button></div>}
              <div className="auto-render-file-row"><span title={lutPath}>{lutPath ? lutPath.split(/[\\/]/).at(-1) : "No color LUT"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("lut", setLutPath)}>Color LUT (.cube)</button></div>
              <div className="auto-render-file-row"><span title={logoPath}>{logoPath ? logoPath.split(/[\\/]/).at(-1) : "No logo watermark"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("logo", setLogoPath)}>Logo (.png)</button></div>
              <div className="auto-render-file-row"><span title={introPath}>{introPath ? introPath.split(/[\\/]/).at(-1) : "No intro clip"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("video", setIntroPath)}>Intro clip</button></div>
              <div className="auto-render-file-row"><span title={outroPath}>{outroPath ? outroPath.split(/[\\/]/).at(-1) : "No outro clip"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("video", setOutroPath)}>Outro clip</button></div>
              <div className="auto-render-file-row"><span title={sfxPath}>{sfxPath ? sfxPath.split(/[\\/]/).at(-1) : "No SFX cue"}</span><button type="button" className="tiny secondary" onClick={() => void pickRenderPath("audio", setSfxPath)}>SFX cue (.mp3/.wav)</button></div>
            </div>
          </details>
          {renderError && <ErrorNotice message={renderError} compact />}
          {renderResult && <div className="callout success auto-render-result" role="status"><strong>Finished MP4 ready</strong><code title={renderResult.output_path}>{renderResult.output_path}</code><span>{renderResult.duration_s.toFixed(1)} seconds</span><button type="button" className="tiny secondary" onClick={() => void window.electronApi.openOutputFolder(renderResult.output_path)}>Open folder</button>{renderResult.warnings.map((warning) => <small key={warning}>{warning}</small>)}</div>}
        </section>

        <section className={`review-result-banner ${runFailed ? "failed" : latestRun ? "complete" : "idle"}`} aria-live="polite">
          <span className="review-result-dot" aria-hidden="true" />
          <p>{runMessage || "Your latest Premiere run will appear here."}</p>
        </section>

        <details className="review-details-drawer">
          <summary>Details &amp; History</summary>
          <div className="review-details-content">
            {olderRequests.length > 0 && <section className="review-detail-section">
              <h3>Older plans</h3>
              <div className="older-plan-list">{olderRequests.map((request) => <button type="button" className="secondary tiny" key={request.id} onClick={() => onSelectEditingRequest(request.id)}>{request.natural_language.slice(0, 140)}{request.natural_language.length > 140 ? "…" : ""}</button>)}</div>
            </section>}

            {selectedEditingRequest.revisions.length > 0 && <section className="review-detail-section revision-controls">
              <label className="editing-label">View revision<select value={selectedPlanRevision?.id ?? ""} onChange={(event) => onViewRevision(event.target.value)}>{selectedEditingRequest.revisions.map((revision) => <option key={revision.id} value={revision.id}>Revision {revision.revision} · {revision.status}</option>)}</select></label>
              <label className="editing-label">Compare with<select value={compareRevisionId} onChange={(event) => onCompareRevision(event.target.value)}><option value="">Choose revision…</option>{selectedEditingRequest.revisions.filter((revision) => revision.id !== selectedPlanRevision?.id).map((revision) => <option key={revision.id} value={revision.id}>Revision {revision.revision} · {revision.status}</option>)}</select></label>
              {selectedPlanRevision?.revision_instruction && <p className="callout info">Revision request: {selectedPlanRevision.revision_instruction}</p>}
              {compareRevision && <div className="revision-compare-compact"><strong>Revision {compareRevision.revision}</strong><p>{compareRevision.plan?.segments.map((segment) => `${assetName(segment.source_asset_id)} ${timecode(segment.source_in_seconds)}–${timecode(segment.source_out_seconds)}`).join(" → ") || compareRevision.error || `Status: ${compareRevision.status}`}</p><strong>Revision {selectedPlanRevision?.revision}</strong><p>{plan?.segments.map((segment) => `${assetName(segment.source_asset_id)} ${timecode(segment.source_in_seconds)}–${timecode(segment.source_out_seconds)}`).join(" → ") || selectedPlanRevision?.error || `Status: ${selectedPlanRevision?.status}`}</p></div>}
            </section>}

            {plan && <>
              <section className="review-detail-section">
                <h3>Plan overview</h3>
                <p>{plan.interpretation.style} style · {plan.interpretation.pacing} pacing · {plan.export_settings.resolution_width} × {plan.export_settings.resolution_height} · {plan.export_settings.frame_rate} fps</p>
                {plan.interpretation.audience && <p><strong>Audience:</strong> {plan.interpretation.audience}</p>}
                {plan.interpretation.purpose && <p><strong>Purpose:</strong> {plan.interpretation.purpose}</p>}
                {plan.interpretation.required_topics.length > 0 && <p><strong>Required topics:</strong> {plan.interpretation.required_topics.join(", ")}</p>}
                {plan.interpretation.exclusions.length > 0 && <p><strong>Exclude:</strong> {plan.interpretation.exclusions.join(", ")}</p>}
                {plan.global_audio_instructions && <p><strong>Audio:</strong> {plan.global_audio_instructions}</p>}
                {plan.caption_instructions && <p><strong>Captions:</strong> {plan.caption_instructions}</p>}
                {plan.intro_instructions && <p><strong>Intro:</strong> {plan.intro_instructions}</p>}
                {plan.outro_instructions && <p><strong>Outro:</strong> {plan.outro_instructions}</p>}
                {plan.interpretation.branding_requirements && <p><strong>Branding:</strong> {plan.interpretation.branding_requirements}</p>}
                {plan.interpretation.music_preference && <p><strong>Music:</strong> {plan.interpretation.music_preference}</p>}
              </section>

              {plan.segments.length === 1 && <section className="review-detail-section">
                <h3>Visual timeline</h3>
                <div className="timeline-strip-card">
                  <div className="timeline-strip-head"><strong>{plan.segments.length} planned segments</strong><span>{timecode(0)} → {timecode(Math.max(1, ...plan.segments.map((segment) => segment.timeline_end_seconds)))}</span></div>
                  <div className="timeline-strip">{plan.segments.map((segment, index) => <div key={segment.segment_id} className={`timeline-block ${segment.operation_class}`} style={{ width: `${Math.max(4, ((segment.timeline_end_seconds - segment.timeline_start_seconds) / Math.max(1, ...plan.segments.map((item) => item.timeline_end_seconds))) * 100)}%` }} title={`${index + 1}. ${segment.purpose} (${timecode(segment.timeline_start_seconds)}–${timecode(segment.timeline_end_seconds)})`}><span>{index + 1}</span></div>)}</div>
                </div>
              </section>}

              <section className="review-detail-section">
                <h3>Ordered segments</h3>
                <div className="plan-segments">{plan.segments.map((segment, index) => <article className="plan-segment" key={segment.segment_id}>
                  <header><b>{index + 1}. {segment.purpose}</b><span className={`plan-class ${segment.operation_class}`}>{segment.operation_class}</span></header>
                  <p><strong>Source:</strong> {assetName(segment.source_asset_id)} · {timecode(segment.source_in_seconds)}–{timecode(segment.source_out_seconds)}</p>
                  <p><strong>Timeline:</strong> {timecode(segment.timeline_start_seconds)}–{timecode(segment.timeline_end_seconds)} · {segment.transition_from_previous ?? "opening cut"}</p>
                  {segment.audio_instructions && <p>{/(?:video_track_index|camera_track_index|master_in_seconds|sync_offset_seconds|tighten_pauses|pause_padding_seconds)=/.test(segment.audio_instructions) ? <details className="technical-details"><summary>Technical flags</summary><code>{segment.audio_instructions}</code></details> : segment.audio_instructions}</p>}
                  {segment.captions_enabled && <small>Captions enabled</small>}
                  {segment.transcript_evidence?.map((item, evidenceIndex) => <small key={evidenceIndex}>Transcript: “{item.text}” · {timecode(item.start_seconds)}–{timecode(item.end_seconds)}</small>)}
                  {segment.visual_evidence?.filter((item) => !item.b_roll).map((item) => <small key={item.ref_id}>Visual scene: {item.filename} · {timecode(item.start_seconds)}–{timecode(item.end_seconds)} · {item.description}</small>)}
                </article>)}</div>
              </section>

              {plan.decisions.length > 0 && <section className="review-detail-section"><h3>Editing decisions</h3><div className="plan-decisions">{plan.decisions.map((decision, index) => <article key={`${decision.operation}-${index}`}><b>{decision.operation.replaceAll("_", " ")}</b><span>{decision.rationale}</span></article>)}</div></section>}
            </>}

            <section className="review-detail-section review-run-history">
              <div className="review-details-heading"><h3>Run history</h3><button type="button" className="tiny secondary" onClick={onClearExecutionHistory} disabled={clearingHistory}>{clearingHistory ? "Clearing…" : "Clear history"}</button></div>
              {historyFeedback && (historyFeedback.startsWith("History cleared") ? <p className="callout success">{historyFeedback}</p> : <ErrorNotice message={historyFeedback} compact />)}
              {executionJobs.length === 0 && <p>No Premiere runs yet.</p>}
              {executionJobs.map((job) => <article className="review-run-item" key={job.id}>
                <b>Revision {job.revision} · {job.status}</b>
                <span>{job.error ?? `${job.operations.filter((operation) => operation.status === "succeeded").length} of ${job.operations.length} steps completed`}</span>
                {!['completed', 'failed', 'cancelled'].includes(job.status) && <button type="button" className="tiny secondary" onClick={() => onCancelExecution(job.id)}>Cancel run</button>}
                <details className="quiet-details"><summary>Operation log ({job.operations.length})</summary>{job.operations.map((operation) => <small key={operation.id}>{operation.kind.replaceAll("_", " ")} · {operation.status}{operation.error ? ` · ${operation.error}` : ""}{operation.result?.scale_warning ? ` · ${String(operation.result.scale_warning)}` : ""}</small>)}</details>
              </article>)}
              <label className="checkbox-label force-replace-toggle"><input type="checkbox" checked={forceRePlace} onChange={(event) => onForceRePlaceChange(event.target.checked)} />Force re-place for a clean test re-run</label>
              {forceRePlace && <small className="muted">Matching clips on the selected sequence will be replaced at their planned track and start times.</small>}
              <details className="quiet-details"><summary>Pre-flight and technical notes</summary>
                <p>{requiredCapabilitiesReady ? "CEP supports media import and clip placement." : "Open and connect the CEP panel, then confirm media import and clip placement are available."}</p>
                <p>{canAutoCreateSequence ? `Premiere will create a sequence from the primary camera with ${requiredVideoTracks} video tracks.` : targetSequence ? `${targetSequence.name}: ${targetSequence.videoTracks ?? "?"} video tracks and ${targetSequence.audioTracks ?? "?"} audio tracks.` : "Choose a target sequence or connect Premiere to create one automatically."}</p>
                {requiredAudioTracks > 0 && <p>{enoughAudioTracks ? `${requiredAudioTracks} audio tracks are available for master and camera audio.` : `This sequence needs ${requiredAudioTracks} audio tracks for master and camera audio.`}</p>}
                {executionSourceIds.map((id) => { const asset = assets.find((item) => item.id === id); if (!asset) return null; const allowed = (engine.authorized_media_paths ?? []).some((path) => path.replace(/\\/g, "/").toLowerCase() === asset.original_path.replace(/\\/g, "/").toLowerCase()); return <p key={id}>{asset.filename}: {allowed ? "authorized" : "not authorized in Premiere"}</p>; })}
                <label className="editing-label">Target sequence<select value={targetSequenceId} onChange={(event) => onTargetSequenceChange(event.target.value)}><option value="">Use active sequence ({engine.active_sequence_name ?? "none"})</option>{(engine.sequences ?? []).map((sequence) => <option key={sequence.id} value={sequence.id}>{sequence.name} · V{sequence.videoTracks ?? "?"}/A{sequence.audioTracks ?? "?"}</option>)}</select></label>
              </details>
              <div className="optional-clip-pickers">
                <h4>Optional intro and outro clips</h4>
                <p>Choose imported video clips to place before or after the edit. Leave either set to None to skip it.</p>
                <label className="editing-label">Intro<select value={introClipAssetId} onChange={(event) => setIntroClipAssetId(event.target.value)}><option value="">None</option>{assets.filter((asset) => asset.media_kind === "video").map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}</select></label>
                <label className="editing-label">Outro<select value={outroClipAssetId} onChange={(event) => setOutroClipAssetId(event.target.value)}><option value="">None</option>{assets.filter((asset) => asset.media_kind === "video").map((asset) => <option key={asset.id} value={asset.id}>{asset.filename}</option>)}</select></label>
              </div>
            </section>
          </div>
        </details>

      </>}

      <section className="review-step-five" id="delivery-step">
        <div className="review-step-five-heading"><div><p className="eyebrow">STEP 5 · FINAL CHECK</p><h2>Review your edit</h2><p className="section-help">Confirm the Premiere run and note any finishing work before delivery.</p></div><div className="review-step-five-actions"><button type="button" className="secondary" onClick={onNavigateToStep3}>Back to Step 3</button><button type="button" onClick={onNavigateToStep4}>Open Step 4</button></div></div>
        <div className="review-step-five-grid"><article><h3>Ready in Premiere</h3><p>{engine.connected ? "Premiere is connected." : "Premiere is not connected right now."}</p><p>{selectedPlanRevision?.approval_status === "approved" ? "The selected plan is approved." : "The selected plan still needs approval."}</p><p>{executionJobs[0]?.status === "completed" ? `Latest run completed with ${executionJobs[0].operations.filter((operation) => operation.status === "succeeded").length} successful steps.` : executionJobs[0] ? `Latest run: ${executionJobs[0].status}.` : "No Premiere run has been recorded yet."}</p></article><article><h3>Manual finishing pass</h3><p>Check captions, color, and music in Premiere if they are part of your delivery.</p><p>Review framing and audio levels before exporting the final file.</p></article></div>
        {latestPlanRevision && !["queued", "processing"].includes(latestPlanRevision.status) && <section className="revision-form review-revise-card">
          <label className="editing-label" htmlFor="revision-instruction">Revise this plan</label>
          <textarea id="revision-instruction" className="editing-instructions compact-textarea" value={revisionInstruction} onChange={(event) => onRevisionInstructionChange(event.target.value)} placeholder="Describe what you want changed in this plan." maxLength={4000} />
          <button type="button" onClick={onReviseEditingPlan} disabled={!editingPlanConfig?.configured || revisionInstruction.trim().length < 3}>Generate next revision</button>
        </section>}
        {qualityReports.length > 0 && <><h3>Export checks</h3>
        {qualityReports.map((report) => <article key={report.id} className="quality-report-card">
          <b>{report.status === "failed" || (report.status === "completed" && !report.verified) ? "Failed verification" : report.delivery_status === "delivered" ? "Delivered" : report.approval_status === "approved" ? "Approved" : report.verified ? "Awaiting approval" : "Quality review required"}</b>
          <span>{report.output_path}</span><span>{report.report?.summary ?? report.error ?? "Premiere export recorded; waiting for verification."}</span>
          {report.metadata && <small>{String(report.metadata.width ?? "?")}×{String(report.metadata.height ?? "?")} · {Number(report.metadata.duration ?? 0).toFixed(2)} sec · {String(report.metadata.frame_rate ?? "?")} fps</small>}
          {report.report?.issues.map((issue: QualityIssue, index) => { const key = `${issue.name}:${issue.timestamp_seconds ?? ""}`; return <label className="editing-original-request" key={`${key}:${index}`}><input type="checkbox" checked={(qualityIssueSelection[report.id] ?? []).includes(key)} onChange={(event) => onToggleQualityIssue(report.id, key, event.target.checked)} />{issue.severity.toUpperCase()} · {issue.message}{issue.timestamp_seconds !== null ? ` · ${timecode(issue.timestamp_seconds)}` : ""}</label>; })}
          {report.status === "completed" && <div className="plan-status"><button type="button" className="tiny secondary" onClick={() => onReviewExport(report.id)}>AI review selected frames</button><button type="button" className="tiny secondary" onClick={() => void window.electronApi.copyOutputPath(report.output_path)}>Copy file path</button><button type="button" className="tiny secondary" onClick={() => void window.electronApi.openOutputFolder(report.output_path)}>Open output folder</button>{report.verified && report.approval_status !== "approved" && <button type="button" onClick={() => onApproveQuality(report.id)}>Approve verified export</button>}{report.approval_status === "approved" && report.delivery_status !== "delivered" && <button type="button" onClick={() => onDeliverQuality(report.id)}>Mark delivered</button>}</div>}
          {(report.status === "completed" || report.status === "failed") && <><textarea className="editing-instructions compact-textarea" value={qualityRevisionText[report.id] ?? ""} onChange={(event) => onQualityRevisionTextChange(report.id, event.target.value)} placeholder="Describe the correction to request" maxLength={4000} /><button type="button" className="tiny secondary" onClick={() => onRequestQualityRevision(report)}>Request revised plan</button></>}
        </article>)}</>}
      </section>
    </div>
  );
}
