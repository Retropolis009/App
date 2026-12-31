export type Project = { id: string; name: string; is_active: boolean };

export type Asset = {
  id: string;
  filename: string;
  original_path: string;
  file_size: number;
  media_kind: string;
  metadata: Record<string, unknown> | null;
  thumbnail_status: string;
  analysis_status: string;
  processing_error: string | null;
  thumbnail_error: string | null;
  analysis_results: Record<string, { status: string; result: Record<string, unknown> | null; error: string | null }>;
};

export type ProjectSync = {
  master_asset_id: string;
  clips: Array<{ asset_id: string; filename?: string; offset_seconds?: number | null; offset_ms?: number; offset_frames?: number; confidence: number; drift_ms_per_hour?: number; drift_warning?: boolean; manual_review_required: boolean; manual_override?: boolean; sample_rate_warning?: boolean; vfr_warning?: boolean; reason?: string }>;
  warning?: string;
};

export type Job = {
  id: string;
  asset_id: string;
  filename: string;
  kind: string;
  status: string;
  progress: number;
  progress_known: boolean;
  stage: string;
  error: string | null;
  attempts: number;
  completed_stages: string[];
};

export type ToolState = {
  available: boolean;
  path: string | null;
  version: string | null;
  error: string | null;
};

export type TranscriptionConfig = {
  provider: string;
  model: string;
  task?: "transcribe" | "translate";
  configured: boolean;
  word_timestamps: boolean;
  configuration_help: string | null;
  deprecated?: boolean;
  warning?: string | null;
  diarization?: { package_installed: boolean; token_configured: boolean; configured: boolean; setup_note: string | null };
};

export type Transcript = {
  id: string;
  status: string;
  provider: string;
  model: string;
  language: string | null;
  text: string;
  segments: { text: string; start_seconds: number; end_seconds: number; speaker_id: string | null }[];
  words: { text: string; start_seconds: number; end_seconds: number; speaker_id: string | null }[];
  speakers: string[];
  error: string | null;
  audio_analysis: {
    silence_intervals: {
      start_seconds: number;
      end_seconds: number;
      duration_seconds: number;
      previous_word_index: number | null;
      next_word_index: number | null;
    }[];
    speech_candidates: {
      start_seconds: number;
      end_seconds: number;
      duration_seconds: number;
      word_indexes: number[];
    }[];
  };
};

export type VisualConfig = {
  provider: string;
  model: string;
  configured: boolean;
  sample_every: number;
  max_frames: number;
  configuration_help: string | null;
};

export type VisualScene = {
  scene_index: number;
  start_seconds: number;
  end_seconds: number;
  frame_timestamp_seconds: number;
  description: string;
  subjects: string[];
  objects: string[];
  actions: string[];
  framing: string;
  visual_events: string[];
  on_screen_text: string[];
  editing_moments: string[];
  confidence: number | null;
  spoken_text: string;
  speech_present: boolean | null;
};

export type VisualAnalysis = {
  status: string;
  provider: string;
  model: string;
  scenes: VisualScene[];
  error: string | null;
};

export type VisualSearchResult = {
  asset_id: string;
  filename: string;
  scene: VisualScene;
};

export type EditingPlanConfig = {
  provider: string;
  model: string;
  configured: boolean;
  configuration_help: string | null;
};

export type PlanOverlay = {
  text: string;
  purpose: string;
  timeline_start_seconds: number;
  timeline_end_seconds: number;
};

export type EditingSegment = {
  segment_id: string;
  source_asset_id: string;
  source_in_seconds: number;
  source_out_seconds: number;
  timeline_start_seconds: number;
  timeline_end_seconds: number;
  purpose: string;
  operation_class: "required" | "recommended" | "optional";
  transcript_refs: string[];
  transcript_evidence?: { ref_id: string; text: string; speaker_id: string | null; start_seconds: number; end_seconds: number }[];
  visual_scene_refs: string[];
  visual_evidence?: {
    ref_id: string;
    filename: string;
    description: string;
    start_seconds: number;
    end_seconds: number;
    frame_timestamp_seconds: number;
    b_roll: boolean;
  }[];
  b_roll_placements: {
    visual_scene_ref: string;
    source_in_seconds: number;
    source_out_seconds: number;
    timeline_start_seconds: number;
    timeline_end_seconds: number;
    purpose: string;
  }[];
  audio_instructions: string;
  captions_enabled: boolean;
  titles_overlays: PlanOverlay[];
  transition_from_previous: string | null;
};

export type EditingPlan = {
  schema_version: string;
  project_id: string;
  plan_title: string;
  interpretation: {
    target_duration_seconds: number;
    aspect_ratio: string;
    style: string;
    pacing: string;
    audience: string;
    purpose: string;
    required_topics: string[];
    exclusions: string[];
    caption_requirements: string;
    branding_requirements: string;
    music_preference: string;
    intro_requirements: string;
    outro_requirements: string;
  };
  source_asset_ids: string[];
  segments: EditingSegment[];
  decisions: { operation: string; operation_class: "required" | "recommended" | "optional"; rationale: string }[];
  global_audio_instructions: string;
  caption_instructions: string;
  intro_instructions: string;
  outro_instructions: string;
  export_settings: {
    container: string;
    video_codec: string;
    audio_codec: string;
    resolution_width: number;
    resolution_height: number;
    frame_rate: number;
    aspect_ratio: string;
  };
};

export type PlanRevision = {
  id: string;
  revision: number;
  revision_instruction: string;
  status: string;
  plan: EditingPlan | null;
  validation: { valid: boolean; errors: string[]; requested_duration_seconds: number | null; duration_tolerance_seconds: number } | null;
  approval_status: string;
  error: string | null;
  job_id: string | null;
};

export type ExecutionJob = {
  id: string;
  revision: number;
  status: string;
  progress: number;
  error: string | null;
  final_approval_status: string;
  warnings?: string[];
  operations: { id: string; kind: string; status: string; supported: boolean; error: string | null; result: Record<string, unknown> | null }[];
  readiness?: { ready: boolean; reason: string };
};

export type QualityIssue = {
  name: string;
  category: string;
  status: string;
  severity: string;
  message: string;
  timestamp_seconds: number | null;
  reference: string | null;
};

export type QualityReport = {
  id: string;
  execution_job_id: string;
  revision_id: string;
  output_path: string;
  status: string;
  verified: boolean;
  sha256: string | null;
  metadata: Record<string, unknown> | null;
  report: { summary: string; counts: Record<string, number>; issues: QualityIssue[]; checks: QualityIssue[] } | null;
  error: string | null;
  approval_status: string;
  delivery_status: string;
  verified_at: string | null;
  delivered_at: string | null;
  reviews: {
    id: string;
    model: string;
    recommendations: {
      summary: string;
      recommendations: {
        severity: string;
        category: string;
        recommendation: string;
        evidence: string;
        timestamp_seconds: number | null;
        segment_id: string | null;
      }[];
    };
  }[];
};

export type PremiereProjectLink = {
  project_id: string;
  premiere_project_guid: string;
  premiere_project_name: string;
  updated_at: string;
} | null;

export type EditingRequest = {
  id: string;
  project_id: string;
  natural_language: string;
  source_asset_ids: string[];
  status: string;
  revisions: PlanRevision[];
  created_at?: string;
  updated_at?: string;
};

export type PinnedSceneNote = {
  id: string;
  assetName: string;
  sceneIndex: number;
  startSeconds: number;
  endSeconds: number;
  description: string;
};

export type PinnedTranscriptNote = {
  id: string;
  assetName: string;
  startSeconds: number;
  endSeconds: number;
  speaker: string | null;
  text: string;
};

export function fmt(value: unknown): string {
  return typeof value === "number"
    ? value.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : value == null
      ? "—"
      : String(value);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(0)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

export function timecode(value: number): string {
  const safe = Number.isFinite(value) && value >= 0 ? value : 0;
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${seconds.toFixed(2).padStart(5, "0")}`;
}

export function formatDuration(seconds: number): string {
  const safe = Math.max(0, seconds);
  if (safe < 60) return `${safe.toFixed(1)}s`;
  const mins = Math.floor(safe / 60);
  const secs = Math.round(safe % 60);
  return `${mins}m ${secs}s`;
}
export function actionableError(error: unknown, action: string): string {
  let message = error instanceof Error ? error.message : String(error);
  message = message.replace(/^Error invoking remote method '[^']+':\s*Error:\s*/i, "").replace(/^Error:\s*/i, "").trim();
  if (/no completed transcript|transcription or visual analysis|no transcript/i.test(message)) return "No transcript — click Create transcript in Step 2, then retry.";
  if (/no available API credits|insufficient_quota|quota.*(credit|usage)|credits.*(empty|unavailable|limit)/i.test(message)) return "No OpenAI credits — use Build & conform rough cut for offline editing.";
  if (/not authorized|authorize this source/i.test(message)) return `What happened: Premiere has not authorized all required media. Next: click “Select and import media into active project” in the CEP panel, then retry ${action}. ${message}`;
  if (/disconnected|cannot reach|failed to fetch|networkerror/i.test(message)) return `What happened: The Premiere connection is unavailable. Next: open AI Video Automation (CEP), click Connect, then retry ${action}.`;
  if (/sequence/i.test(message) && /active|create|available|target/i.test(message)) return `What happened: Premiere has no usable target sequence. Next: activate or select a sequence in Premiere, click Refresh Premiere status in CEP, then retry ${action}.`;
  return `What happened: ${message}. Next: check the inline details and correct the listed issue, then retry ${action}.`;
}
