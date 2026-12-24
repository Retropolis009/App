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
  onExecutePlan: (revisionId: string) => void;
  executionError: string;
  executionBusy?: boolean;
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
  editingRequests,
  selectedEditingRequestId,
  onSelectEditingRequest,
  selectedEditingRequest,
  selectedPlanRevision,
  latestPlanRevision,
  onViewRevision,
  compareRevisionId,
  onCompareRevision,
  compareRevision,
  assets,
  engine,
  premiereProjectLink,
  executionJobs,
  qualityReports,
  qualityRevisionText,
  onQualityRevisionTextChange,
  qualityIssueSelection,
  onToggleQualityIssue,
  revisionInstruction,
  onRevisionInstructionChange,
  onReviseEditingPlan,
  editingPlanConfig,
  onApprovePlan,
  onLinkPremiereProject,
  onExecutePlan,
  executionError,
  executionBusy = false,
  executionSummary = "",
  onClearExecutionHistory = () => undefined,
  clearingHistory = false,
  historyFeedback = "",
  syncResult = null,
  targetSequenceId = "",
  onTargetSequenceChange = () => undefined,
  forceRePlace = false,
  onForceRePlaceChange = () => undefined,
  onCancelExecution,
  onReviewExport,
  onApproveQuality,
  onDeliverQuality,
  onRequestQualityRevision,
}: PlanReviewPanelProps) {
  const selectedPlanErrors = selectedPlanRevision?.validation?.errors ?? [];
  const plan = selectedPlanRevision?.plan ?? null;
  const totalTimelineDuration = plan
    ? Math.max(
        plan.interpretation.target_duration_seconds || 0,
        ...plan.segments.map((segment) => segment.timeline_end_seconds),
        1
      )
    : 1;

  const assetName = (id: string) => assets.find((asset) => asset.id === id)?.filename ?? id;
  const targetSequence = engine.sequences?.find((sequence) => sequence.id === (targetSequenceId || engine.active_sequence_id));
  const requiredVideoTracks = plan?.plan_title === "Offline podcast rough cut"
    ? Math.max(2, new Set(plan.source_asset_ids.filter((id) => assets.find((asset) => asset.id === id)?.media_kind === "video")).size + 1)
    : 1;
  const enoughVideoTracks = Boolean(targetSequence && (targetSequence.videoTracks ?? 0) >= requiredVideoTracks);
  const masterSyncReady = Boolean(syncResult && assets.find((asset) => asset.id === syncResult.master_asset_id)?.media_kind === "audio" && syncResult.clips.some((clip) => clip.asset_id === syncResult.master_asset_id && !clip.manual_review_required));
  const requiredAudioTracks = masterSyncReady && plan?.source_asset_ids.some((id) => assets.find((asset) => asset.id === id)?.media_kind === "video") ? 2 : 0;
  const enoughAudioTracks = requiredAudioTracks === 0 || Boolean(targetSequence && (targetSequence.audioTracks ?? 0) >= requiredAudioTracks);
  const sourcesAuthorized = (plan?.source_asset_ids ?? []).every((id) => {
    const asset = assets.find((item) => item.id === id);
    return Boolean(asset && (engine.authorized_media_paths ?? []).some((path) => path.replace(/\\/g, "/").toLowerCase() === asset.original_path.replace(/\\/g, "/").toLowerCase()));
  });
  const requiredCapabilitiesReady = ["media_import", "clip_place"].every((capability) => engine.capabilities?.includes(capability));
  const executionBlocked = !engine.connected || !engine.project_guid || premiereProjectLink?.premiere_project_guid !== engine.project_guid || !enoughVideoTracks || !enoughAudioTracks || !sourcesAuthorized || !requiredCapabilitiesReady;
  const projectLinked = Boolean(engine.project_guid && premiereProjectLink?.premiere_project_guid === engine.project_guid);
  const syncNeedsReview = !syncResult || (syncResult.clips ?? []).some((clip) => clip.manual_review_required || clip.confidence < 0.55 || clip.drift_warning);
  const requiredFiles = (plan?.source_asset_ids ?? []).map((id) => assets.find((asset) => asset.id === id)).filter((asset): asset is Asset => Boolean(asset));

  return (
    <div className="plan-review-wrapper">
      {editingRequests.length > 0 && (
        <label className="editing-label">
          Saved editing requests ({editingRequests.length})
          <select value={selectedEditingRequestId} onChange={(event) => onSelectEditingRequest(event.target.value)}>
            {editingRequests.map((item) => (
              <option key={item.id} value={item.id}>
                {item.natural_language.slice(0, 100)} · {item.status}
              </option>
            ))}
          </select>
        </label>
      )}

      {selectedEditingRequest && (
        <>
          <div className="request-summary-card">
            <p className="editing-original-request">
              <strong>Original prompt:</strong> {selectedEditingRequest.natural_language}
            </p>
            <p className="editing-sources">
              <strong>Source context:</strong> {selectedEditingRequest.source_asset_ids.map(assetName).join(", ")}
            </p>
          </div>

          {selectedEditingRequest.revisions.length > 0 && (
            <div className="revision-controls">
              <label className="editing-label">
                View revision
                <select value={selectedPlanRevision?.id ?? ""} onChange={(event) => onViewRevision(event.target.value)}>
                  {selectedEditingRequest.revisions.map((revision) => (
                    <option key={revision.id} value={revision.id}>
                      Revision {revision.revision} · {revision.status}
                      {revision.approval_status === "approved" ? " · approved" : ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="editing-label">
                Compare with
                <select value={compareRevisionId} onChange={(event) => onCompareRevision(event.target.value)}>
                  <option value="">Choose revision…</option>
                  {selectedEditingRequest.revisions
                    .filter((revision) => revision.id !== selectedPlanRevision?.id)
                    .map((revision) => (
                      <option key={revision.id} value={revision.id}>
                        Revision {revision.revision} · {revision.status}
                      </option>
                    ))}
                </select>
              </label>
            </div>
          )}

          {selectedPlanRevision?.revision_instruction && (
            <p className="callout info">
              <strong>Revision instruction:</strong> {selectedPlanRevision.revision_instruction}
            </p>
          )}

          <div className="plan-status">
            <strong>Revision status: {selectedPlanRevision?.status ?? "Queued"}</strong>
            {selectedPlanRevision?.validation && (
              <span className={`status-tag ${selectedPlanRevision.validation.valid ? "ok" : "bad"}`}>
                {selectedPlanRevision.validation.valid ? "Validated ✓" : "Validation rejected"}
              </span>
            )}
            {selectedPlanRevision?.approval_status === "approved" && (
              <span className="status-tag ok">Approved for execution</span>
            )}
          </div>

          {selectedPlanRevision?.error && (
            <p className="error" role="alert">
              {selectedPlanRevision.error}
            </p>
          )}

          {selectedPlanErrors.length > 0 && (
            <ul className="plan-errors">
              {selectedPlanErrors.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          )}

          {plan && (
            <>
              <div className="plan-overview">
                <div>
                  <small>Target format</small>
                  <b>
                    {plan.interpretation.target_duration_seconds.toFixed(1)} sec · {plan.interpretation.aspect_ratio}
                  </b>
                </div>
                <div>
                  <small>Style &amp; pacing</small>
                  <b>
                    {plan.interpretation.style} · {plan.interpretation.pacing}
                  </b>
                </div>
                <div>
                  <small>Audience &amp; purpose</small>
                  <b>
                    {plan.interpretation.audience} · {plan.interpretation.purpose}
                  </b>
                </div>
                <div>
                  <small>Export target</small>
                  <b>
                    {plan.export_settings.resolution_width} × {plan.export_settings.resolution_height} ·{" "}
                    {plan.export_settings.frame_rate} fps · {plan.export_settings.container.toUpperCase()}
                  </b>
                </div>
              </div>

              {plan.segments.length > 0 && (
                <div className="timeline-strip-card">
                  <div className="timeline-strip-head">
                    <strong>Visual timeline preview</strong>
                    <span>{timecode(0)} → {timecode(totalTimelineDuration)}</span>
                  </div>
                  <div className="timeline-strip">
                    {plan.segments.map((segment, index) => {
                      const widthPct = Math.max(
                        4,
                        ((segment.timeline_end_seconds - segment.timeline_start_seconds) / totalTimelineDuration) * 100
                      );
                      return (
                        <div
                          key={segment.segment_id}
                          className={`timeline-block ${segment.operation_class}`}
                          style={{ width: `${widthPct}%` }}
                          title={`${index + 1}. ${segment.purpose} (${timecode(segment.timeline_start_seconds)}–${timecode(segment.timeline_end_seconds)})`}
                        >
                          <span>{index + 1}</span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="plan-decisions">
                <h3>Editing decisions ({plan.decisions.length})</h3>
                {plan.decisions.map((decision, index) => (
                  <article key={`${decision.operation}-${index}`}>
                    <span className={`plan-class ${decision.operation_class}`}>{decision.operation_class}</span>
                    <b>{decision.operation.replaceAll("_", " ")}</b>
                    <span>{decision.rationale}</span>
                  </article>
                ))}
              </div>

              <p className="editing-original-request">
                <strong>Required topics:</strong> {plan.interpretation.required_topics.join(", ") || "None specified"} ·{" "}
                <strong>Exclude:</strong> {plan.interpretation.exclusions.join(", ") || "None specified"}
              </p>

              <h3>Ordered segments ({plan.segments.length})</h3>
              <div className="plan-segments">
                {plan.segments.map((segment, index) => (
                  <article className="plan-segment" key={segment.segment_id}>
                    <header>
                      <b>
                        {index + 1}. {segment.purpose}
                      </b>
                      <span className={`plan-class ${segment.operation_class}`}>{segment.operation_class}</span>
                    </header>
                    <p>
                      <strong>Source:</strong> {assetName(segment.source_asset_id)} ·{" "}
                      {timecode(segment.source_in_seconds)}–{timecode(segment.source_out_seconds)}
                    </p>
                    <p>
                      <strong>Timeline:</strong> {timecode(segment.timeline_start_seconds)}–
                      {timecode(segment.timeline_end_seconds)} · {segment.transition_from_previous ?? "opening cut"}
                    </p>
                    <p>
                      {/(?:video_track_index|camera_track_index|master_in_seconds|sync_offset_seconds)=/.test(segment.audio_instructions) ? <details className="technical-details"><summary>Technical Details</summary><code>{segment.audio_instructions}</code></details> : segment.audio_instructions}
                      {segment.captions_enabled ? " · Captions enabled" : " · Captions off"}
                    </p>
                    {segment.transcript_evidence?.map((item, evidenceIndex) => (
                      <small key={evidenceIndex}>
                        <strong>Transcript:</strong> “{item.text}”{item.speaker_id ? ` · ${item.speaker_id}` : ""} ·{" "}
                        {timecode(item.start_seconds)}–{timecode(item.end_seconds)}
                      </small>
                    ))}
                    {segment.transcript_refs.length > 0 && !segment.transcript_evidence?.length && (
                      <small>Transcript references: {segment.transcript_refs.join(", ")}</small>
                    )}
                    {segment.visual_evidence
                      ?.filter((item) => !item.b_roll)
                      .map((item) => (
                        <small key={item.ref_id}>
                          <strong>Visual scene:</strong> {item.filename} · {timecode(item.start_seconds)}–
                          {timecode(item.end_seconds)} · {item.description}
                        </small>
                      ))}
                    {segment.b_roll_placements.map((placement, placementIndex) => {
                      const evidence = segment.visual_evidence?.find((item) => item.ref_id === placement.visual_scene_ref);
                      return (
                        <small key={`${placement.visual_scene_ref}:${placementIndex}`}>
                          <strong>B-roll:</strong> {evidence?.filename ?? "Selected footage"} · Source{" "}
                          {timecode(placement.source_in_seconds)}–{timecode(placement.source_out_seconds)} → timeline{" "}
                          {timecode(placement.timeline_start_seconds)}–{timecode(placement.timeline_end_seconds)} ·{" "}
                          {placement.purpose}
                          {evidence ? ` · ${evidence.description}` : ""}
                        </small>
                      );
                    })}
                    {segment.titles_overlays.map((overlay, overlayIndex) => (
                      <small key={overlayIndex}>
                        <strong>Overlay:</strong> “{overlay.text}” · {overlay.purpose} ·{" "}
                        {timecode(overlay.timeline_start_seconds)}–{timecode(overlay.timeline_end_seconds)}
                      </small>
                    ))}
                  </article>
                ))}
              </div>

              <div className="plan-notes">
                <p><strong>Audio:</strong> {plan.global_audio_instructions}</p>
                <p><strong>Captions:</strong> {plan.caption_instructions}</p>
                <p><strong>Intro:</strong> {plan.intro_instructions}</p>
                <p><strong>Outro:</strong> {plan.outro_instructions}</p>
                <p><strong>Branding:</strong> {plan.interpretation.branding_requirements}</p>
                <p><strong>Music:</strong> {plan.interpretation.music_preference}</p>
              </div>
            </>
          )}

          {compareRevision && (
            <div className="revision-compare">
              <h3>Revision comparison</h3>
              <div>
                <section>
                  <b>Revision {compareRevision.revision}</b>
                  {compareRevision.plan ? (
                    <p>
                      {compareRevision.plan.segments
                        .map(
                          (segment) =>
                            `${assetName(segment.source_asset_id)} ${timecode(segment.source_in_seconds)}–${timecode(
                              segment.source_out_seconds
                            )} · ${segment.purpose}`
                        )
                        .join(" → ")}
                    </p>
                  ) : (
                    <p>
                      {compareRevision.status}: {compareRevision.error ?? "No plan available"}
                    </p>
                  )}
                </section>
                <section>
                  <b>Revision {selectedPlanRevision?.revision}</b>
                  {selectedPlanRevision?.plan ? (
                    <p>
                      {selectedPlanRevision.plan.segments
                        .map(
                          (segment) =>
                            `${assetName(segment.source_asset_id)} ${timecode(segment.source_in_seconds)}–${timecode(
                              segment.source_out_seconds
                            )} · ${segment.purpose}`
                        )
                        .join(" → ")}
                    </p>
                  ) : (
                    <p>
                      {selectedPlanRevision?.status}: {selectedPlanRevision?.error ?? "No plan available"}
                    </p>
                  )}
                </section>
              </div>
            </div>
          )}

          {selectedPlanRevision?.status === "completed" && selectedPlanRevision.validation?.valid && (
            <button
              className="approve-plan approve-plan-button"
              onClick={() => onApprovePlan(selectedPlanRevision.id)}
              disabled={selectedPlanRevision.approval_status === "approved"}
            >
              {selectedPlanRevision.approval_status === "approved" ? "Approved plan ✓" : "Approve validated plan"}
            </button>
          )}

          {selectedPlanRevision?.approval_status === "approved" && (
            <div className="plan-status execute-bar" id="run-step">
              <span className="optional-hint">Sequence preset · Export · Vertical reframe: Optional</span>
              {engine.connected && engine.project_guid && (
                <button className="tiny secondary" onClick={onLinkPremiereProject}>
                  {premiereProjectLink?.premiere_project_guid === engine.project_guid
                    ? `Linked: ${premiereProjectLink?.premiere_project_name}`
                    : `Link active Premiere project (${engine.project_name ?? engine.project_guid})`}
                </button>
              )}
              <details className="preflight-details" open={executionBlocked}>
                <summary className="preflight-pills" aria-label="Premiere pre-flight checklist">
                  <span className="preflight-title">Pre-flight</span>
                  <span className={`status-pill ${engine.connected && requiredCapabilitiesReady ? "ok" : "bad"}`}>CEP</span>
                  <span className={`status-pill ${projectLinked ? "ok" : "bad"}`}>Project</span>
                  <span className={`status-pill ${enoughVideoTracks && enoughAudioTracks ? "ok" : "bad"}`}>Sequence</span>
                  <span className={`status-pill ${sourcesAuthorized ? "ok" : "bad"}`}>Authorized</span>
                  <span className={`status-pill ${syncNeedsReview ? "warn" : "ok"}`}>Sync</span>
                  {executionBlocked && <span className="preflight-blocked">Fix required items</span>}
                </summary>
                <div className="preflight-checklist" aria-label="Pre-flight details">
                <p className={requiredCapabilitiesReady ? "success" : "error"}>{requiredCapabilitiesReady ? "CEP connected with media import and clip placement." : "Open CEP, click Connect, then refresh status and confirm media import and clip placement."}</p>
                <p className={engine.connected ? "success" : "error"}>{engine.connected ? "✓ Premiere CEP connected" : "✗ Premiere CEP disconnected — open the panel and click Connect"}</p>
                <p className={premiereProjectLink?.premiere_project_guid === engine.project_guid && Boolean(engine.project_guid) ? "success" : "error"}>{premiereProjectLink?.premiere_project_guid === engine.project_guid && engine.project_guid ? `✓ Project linked: ${premiereProjectLink?.premiere_project_name}` : "✗ Premiere project not linked — click Link active Premiere project"}</p>
                <label>Target sequence<select value={targetSequenceId} onChange={(event) => onTargetSequenceChange(event.target.value)}><option value="">Use active sequence ({engine.active_sequence_name ?? "none"})</option>{(engine.sequences ?? []).map((sequence) => <option key={sequence.id} value={sequence.id}>{sequence.name}{sequence.id === engine.active_sequence_id ? " · Active" : ""} · V{sequence.videoTracks ?? "?"}/A{sequence.audioTracks ?? "?"}</option>)}</select></label>
                <p className={enoughVideoTracks ? "success" : "error"}>{enoughVideoTracks ? `Sequence ${targetSequence?.name} has ${targetSequence?.videoTracks} video tracks (need ${requiredVideoTracks})` : `Selected/active sequence needs at least ${requiredVideoTracks} video tracks - choose a sequence with enough tracks`}</p>
                {requiredAudioTracks > 0 && <p className={enoughAudioTracks ? "success" : "error"}>{enoughAudioTracks ? `Sequence ${targetSequence?.name} has ${targetSequence?.audioTracks} audio tracks (need ${requiredAudioTracks})` : `Selected/active sequence needs at least ${requiredAudioTracks} audio tracks - camera audio is routed through A2 and removed; A1 is reserved for master audio`}</p>}
                {selectedPlanRevision.plan?.source_asset_ids.map((id) => { const asset = assets.find((item) => item.id === id); if (!asset) return null; const allowed = (engine.authorized_media_paths ?? []).some((path) => path.replace(/\\/g, "/").toLowerCase() === asset.original_path.replace(/\\/g, "/").toLowerCase()); return <p key={id} className={allowed ? "success" : "error"}>{allowed ? "✓" : "✗"} {asset.filename} {allowed ? "authorized" : "not authorized — click Select and import media into active project in CEP"}</p>; })}
                <p className={syncNeedsReview ? "warning" : "success"}>Sync {syncNeedsReview ? "needs review or has not been analyzed; execution may continue." : "reviewed."} Clip sample-rate details appear beside affected clips.</p>
                </div>
              </details>
              <div className="execution-action-row">
                <button
                  className="execute-plan-button"
                  onClick={() => onExecutePlan(selectedPlanRevision.id)}
                  disabled={
                    executionBusy || executionBlocked
                  }
                >
                  {executionBusy && <span className="inline-spinner" aria-hidden="true" />}{executionBusy ? "Submitting to Premiere…" : "Execute approved plan in Premiere"}
                </button>
                <label className="checkbox-label force-replace-toggle">
                  <input type="checkbox" checked={forceRePlace} onChange={(event) => onForceRePlaceChange(event.target.checked)} />
                  Force re-place for a clean test re-run
                </label>
              </div>
              {forceRePlace && <small className="muted">Matching plan clips on the selected sequence will be replaced at their planned track and start times.</small>}
              {executionError && <ErrorNotice message={executionError} compact />}
              {executionSummary && <p className="callout success action-outcome" role="status">{executionSummary}</p>}
              {!engine.connected && <small>Connect the Premiere CEP or UXP panel before submitting execution.</small>}
              {engine.connected && premiereProjectLink?.premiere_project_guid !== engine.project_guid && (
                <small>Link the intended Premiere project to this app project first.</small>
              )}
            </div>
          )}

          {(
            <div className="plan-decisions">
              <p className="eyebrow">STEP 4</p>
              <div className="execution-history-heading"><h3>Premiere execution history</h3><button className="tiny secondary" type="button" onClick={onClearExecutionHistory} disabled={clearingHistory}>{clearingHistory ? "Clearing…" : "Clear history"}</button></div>
              {historyFeedback && (historyFeedback.startsWith("History cleared") ? <p className="callout success action-outcome" role="status">{historyFeedback}</p> : <ErrorNotice message={historyFeedback} compact />)}
              <p className="section-help">
                Approved plans run in Premiere when its CEP or UXP panel is connected and the correct project is linked.
              </p>
              {executionJobs.slice(0, 1).map((job) => (
                <article key={job.id} className="execution-history-run">
                  <b>
                    Revision {job.revision} · {job.status}
                  </b>
                  <span>{job.error ?? (job.status === "completed" ? `${job.operations.filter((op) => op.status === "succeeded").length} operations completed` : job.readiness?.reason ?? `${job.operations.length} operations`)}</span>
                  {!["completed", "failed", "cancelled"].includes(job.status) && (
                    <button className="tiny secondary" onClick={() => onCancelExecution(job.id)}>
                      Cancel job
                    </button>
                  )}
                  <details className="quiet-details"><summary>Operations ({job.operations.length})</summary>{job.operations.filter((op) => op.kind !== "media_import" || op.status !== "succeeded").map((op) => (
                    <small key={op.id}>
                      {op.kind.replaceAll("_", " ")} · {op.status}
                      {op.supported ? "" : " · unsupported by current Premiere adapter"}
                    </small>
                  ))}</details>
                </article>
              ))}
              {executionJobs.length > 1 && <details className="quiet-details older-runs"><summary>Older runs ({executionJobs.length - 1})</summary>{executionJobs.slice(1).map((job) => <article key={job.id}><b>Revision {job.revision} · {job.status}</b><span>{job.error ?? (job.status === "completed" ? `${job.operations.filter((op) => op.status === "succeeded").length} operations completed` : job.readiness?.reason ?? `${job.operations.length} operations`)}</span><details className="quiet-details"><summary>Operations ({job.operations.length})</summary>{job.operations.map((op) => <small key={op.id}>{op.kind.replaceAll("_", " ")} · {op.status}</small>)}</details></article>)}</details>}
            </div>
          )}

          {qualityReports.length === 0 && <div className="review-latest-run" id="latest-review-run">
            <p className="eyebrow">LATEST PREMIERE RUN</p>
            {executionJobs[0] ? <><h3>{executionJobs[0].status === "completed" ? "Premiere Run Completed" : `Premiere Run ${executionJobs[0].status}`}</h3><p className="section-help">{executionJobs[0].error ?? (executionJobs[0].status === "completed" ? `${executionJobs[0].operations.filter((operation) => operation.status === "succeeded").length} operations completed successfully.` : executionJobs[0].readiness?.reason ?? `${executionJobs[0].operations.length} operations in this run.`)}</p></> : <><h3>No Premiere Run Yet</h3><p className="section-help">The latest execution summary will appear here after a Premiere run. Your source media and editing plan are ready in the earlier steps.</p></>}
          </div>}

          {qualityReports.length > 0 && (
            <div className="plan-decisions" id="delivery-step">
              <p className="eyebrow">STEP 5</p>
              <h3>Review and deliver</h3>
              <p className="section-help">
                Check the export report, request changes if needed, then approve and record delivery.
              </p>
              {qualityReports.map((report) => (
                <article key={report.id} className="quality-report-card">
                  <b>
                    {report.status === "verifying" || report.status === "queued"
                      ? "Verification in progress"
                      : report.status === "failed" || (report.status === "completed" && !report.verified)
                        ? "Failed verification"
                        : report.approval_status === "revision_requested"
                          ? "Revision requested"
                          : report.delivery_status === "delivered"
                            ? "Delivered"
                            : report.approval_status === "approved"
                              ? "Approved"
                              : report.verified
                                ? "Awaiting approval"
                                : "Quality review required"}
                  </b>
                  <span>{report.output_path}</span>
                  <span>
                    {report.report?.summary ??
                      report.error ??
                      "Premiere export recorded; waiting for FFprobe and FFmpeg checks."}
                  </span>
                  {report.metadata && (
                    <small>
                      {String(report.metadata.width ?? "?")}×{String(report.metadata.height ?? "?")} ·{" "}
                      {Number(report.metadata.duration ?? 0).toFixed(2)} sec · {String(report.metadata.frame_rate ?? "?")} fps ·
                      V:{String(report.metadata.video_codec ?? "?")} A:{String(report.metadata.audio_codec ?? "none")}
                    </small>
                  )}
                  {report.sha256 && <small>SHA-256 · {report.sha256}</small>}
                  {report.report && (
                    <small>
                      Critical {report.report.counts.critical ?? 0} · Major {report.report.counts.major ?? 0} · Minor{" "}
                      {report.report.counts.minor ?? 0} · Informational {report.report.counts.informational ?? 0}
                    </small>
                  )}
                  {report.report?.issues.map((issue: QualityIssue, index: number) => {
                    const key = `${issue.name}:${issue.timestamp_seconds ?? ""}`;
                    return (
                      <label className="editing-original-request" key={`${key}:${index}`}>
                        <input
                          type="checkbox"
                          checked={(qualityIssueSelection[report.id] ?? []).includes(key)}
                          onChange={(event) => onToggleQualityIssue(report.id, key, event.target.checked)}
                        />
                        <b>{issue.severity.toUpperCase()}</b> · {issue.message}
                        {issue.timestamp_seconds !== null ? ` · ${timecode(issue.timestamp_seconds)}` : ""}
                      </label>
                    );
                  })}
                  {report.status === "completed" && (
                    <div className="plan-status">
                      <button className="tiny secondary" onClick={() => onReviewExport(report.id)}>
                        AI review selected frames
                      </button>
                      <button
                        className="tiny secondary"
                        onClick={() => void window.electronApi.copyOutputPath(report.output_path)}
                      >
                        Copy file path
                      </button>
                      <button
                        className="tiny secondary"
                        onClick={() => void window.electronApi.openOutputFolder(report.output_path)}
                      >
                        Open output folder
                      </button>
                      {report.verified && report.approval_status !== "approved" && (
                        <button onClick={() => onApproveQuality(report.id)}>Approve verified export</button>
                      )}
                      {report.approval_status === "approved" && report.delivery_status !== "delivered" && (
                        <button onClick={() => onDeliverQuality(report.id)}>Mark delivered</button>
                      )}
                      {report.delivery_status === "delivered" && (
                        <small>
                          Delivered {report.delivered_at ? new Date(report.delivered_at).toLocaleString() : ""}
                        </small>
                      )}
                    </div>
                  )}
                  {report.reviews.map((review) => (
                    <section key={review.id}>
                      <b>AI review · {review.model} (recommendations, not technical verification)</b>
                      <p>{review.recommendations.summary}</p>
                      {review.recommendations.recommendations.map((item, index) => (
                        <small key={index}>
                          {item.severity} · {item.recommendation} Evidence: {item.evidence}
                          {item.timestamp_seconds !== null ? ` · ${timecode(item.timestamp_seconds)}` : ""}
                        </small>
                      ))}
                    </section>
                  ))}
                  {(report.status === "completed" || report.status === "failed") && (
                    <>
                      <textarea
                        className="editing-instructions compact-textarea"
                        value={qualityRevisionText[report.id] ?? ""}
                        onChange={(event) => onQualityRevisionTextChange(report.id, event.target.value)}
                        placeholder="Describe the correction to request from the AI"
                        maxLength={4000}
                      />
                      <button className="tiny secondary" onClick={() => onRequestQualityRevision(report)}>
                        Request revised plan from selected issues and notes
                      </button>
                    </>
                  )}
                </article>
              ))}
            </div>
          )}

          {latestPlanRevision && !["queued", "processing"].includes(latestPlanRevision.status) && (
            <div className="revision-form">
              <label className="editing-label" htmlFor="revision-instruction">
                Revise this plan
              </label>
              <textarea
                id="revision-instruction"
                className="editing-instructions compact-textarea"
                value={revisionInstruction}
                onChange={(event) => onRevisionInstructionChange(event.target.value)}
                placeholder="Tell the AI what to change. Previous plan versions are preserved."
                maxLength={4000}
              />
              <button
                type="button"
                onClick={onReviseEditingPlan}
                disabled={!editingPlanConfig?.configured || revisionInstruction.trim().length < 3}
              >
                Generate next revision
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
