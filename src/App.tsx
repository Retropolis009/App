import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { BackendStatus, EditingEngineStatus } from "../electron/shared/types";
import { EditingPromptBuilder } from "./components/EditingPromptBuilder";
import { PlanReviewPanel } from "./components/PlanReviewPanel";
import { SceneDescriptions } from "./components/SceneDescriptions";
import { SyncPanel } from "./components/SyncPanel";
import { UsageSummary } from "./components/UsageSummary";
import { ErrorNotice } from "./components/ErrorNotice";
import type {
  Asset,
  EditingPlanConfig,
  EditingRequest,
  ExecutionJob,
  Job,
  PinnedSceneNote,
  PinnedTranscriptNote,
  PlanRevision,
  PremiereProjectLink,
  Project,
  ProjectSync,
  QualityIssue,
  QualityReport,
  ToolState,
  Transcript,
  TranscriptionConfig,
  VisualAnalysis,
  VisualConfig,
  VisualSearchResult,
} from "./types";
import { actionableError, fmt, formatBytes, timecode } from "./types";

export function App() {
  const [backend, setBackend] = useState<BackendStatus>({ state: "starting" });
  const [engine, setEngine] = useState<EditingEngineStatus>({
    engine: "premiere_cep",
    connected: false,
    message: "Checking Premiere integration…",
  });
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const projectIdRef = useRef("");
  projectIdRef.current = projectId;
  const [assets, setAssets] = useState<Asset[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [step4Error, setStep4Error] = useState("");
  const [targetSequenceId, setTargetSequenceId] = useState("");
  const [forceRePlace, setForceRePlace] = useState(false);
  const [executionBusy, setExecutionBusy] = useState(false);
  const [executionCooldownSeconds, setExecutionCooldownSeconds] = useState(0);
  const [executionSummary, setExecutionSummary] = useState("");
  const [clearingExecutionHistory, setClearingExecutionHistory] = useState(false);
  const [executionHistoryFeedback, setExecutionHistoryFeedback] = useState("");
  const [planGenerationBusy, setPlanGenerationBusy] = useState(false);
  const [planGenerationFeedback, setPlanGenerationFeedback] = useState("");
  const [tools, setTools] = useState<{ ffmpeg: ToolState; ffprobe: ToolState } | null>(null);
  const [transcriptionConfig, setTranscriptionConfig] = useState<TranscriptionConfig | null>(null);
  const [diarizationMode, setDiarizationMode] = useState<"multi_track" | "single_track">("single_track");
  const [transcriptionTask, setTranscriptionTask] = useState<"transcribe" | "translate">("transcribe");
  const [selectedAssetId, setSelectedAssetId] = useState("");
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [transcriptSearch, setTranscriptSearch] = useState("");
  const [visualConfig, setVisualConfig] = useState<VisualConfig | null>(null);
  const [visualAnalysis, setVisualAnalysis] = useState<VisualAnalysis | null>(null);
  const [visualSearch, setVisualSearch] = useState("");
  const [visualSearchResults, setVisualSearchResults] = useState<VisualSearchResult[]>([]);
  const [visualFrames, setVisualFrames] = useState<Record<string, string>>({});
  const [editingPlanConfig, setEditingPlanConfig] = useState<EditingPlanConfig | null>(null);
  const [editingRequests, setEditingRequests] = useState<EditingRequest[]>([]);
  const [selectedEditingRequestId, setSelectedEditingRequestId] = useState("");
  const [viewRevisionId, setViewRevisionId] = useState("");
  const [editingInstruction, setEditingInstruction] = useState("");
  const [revisionInstruction, setRevisionInstruction] = useState("");
  const [selectedMediaOnly, setSelectedMediaOnly] = useState(false);
  const [tightenDetectedPauses, setTightenDetectedPauses] = useState(false);
  const [compareRevisionId, setCompareRevisionId] = useState("");
  const [executionJobs, setExecutionJobs] = useState<ExecutionJob[]>([]);
  const [qualityReports, setQualityReports] = useState<QualityReport[]>([]);
  const [qualityRevisionText, setQualityRevisionText] = useState<Record<string, string>>({});
  const [qualityIssueSelection, setQualityIssueSelection] = useState<Record<string, string[]>>({});
  const [premiereProjectLink, setPremiereProjectLink] = useState<PremiereProjectLink>(null);
  const [projectSync, setProjectSync] = useState<ProjectSync | null>(null);
  const [activeStep, setActiveStep] = useState<1 | 2 | 3 | 4 | 5>(1);
  const [step3Tab, setStep3Tab] = useState<"transcript" | "prompt">("transcript");
  const [autoAdvance, setAutoAdvance] = useState(() => localStorage.getItem("thepod-auto-advance") !== "false");
  const [workspaceResetBusy, setWorkspaceResetBusy] = useState(false);
  const [workspaceResetError, setWorkspaceResetError] = useState("");
  const freshStartChecked = useRef(false);
  const [stepSuccess, setStepSuccess] = useState(false);
  const [nextBuffered, setNextBuffered] = useState(false);
  const nextBufferTimer = useRef<number | null>(null);
  const executionLock = useRef(false);
  const settingsDrawerRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    if (backend.state !== "connected" || freshStartChecked.current) return;
    let active = true;
    void window.electronApi.mediaRequest<{ start_fresh_on_launch: boolean }>("/media/workspace/config").then((config) => {
      if (!active) return;
      if (config.start_fresh_on_launch) {
        localStorage.clear();
        setAutoAdvance(true);
      }
      freshStartChecked.current = true;
    }).catch(() => undefined);
    return () => { active = false; };
  }, [backend.state]);

  const resetWorkspace = async () => {
    if (workspaceResetBusy) return;
    setWorkspaceResetBusy(true);
    setWorkspaceResetError("");
    try {
      await window.electronApi.mediaRequest("/media/workspace/reset", "POST", {});
      localStorage.clear();
      window.location.reload();
    } catch (err) {
      setWorkspaceResetError(err instanceof Error ? err.message : "Could not reset the workspace.");
    } finally {
      setWorkspaceResetBusy(false);
    }
  };
  const executionCooldownTimer = useRef<number | null>(null);
  const previousMediaStatuses = useRef<Record<string, string>>({});
  const previousExecutionStatuses = useRef<Record<string, string>>({});
  const offlineRoughCutJobs = useRef(new Set<string>());
  const advanceTimer = useRef<number | null>(null);

  useEffect(() => {
    const closeOnOutsideMouseDown = (event: MouseEvent) => {
      const drawer = settingsDrawerRef.current;
      if (!drawer?.open || !(event.target instanceof Node) || drawer.contains(event.target)) return;
      drawer.open = false;
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      const drawer = settingsDrawerRef.current;
      if (event.key !== "Escape" || !drawer?.open) return;
      drawer.open = false;
      drawer.querySelector("summary")?.focus();
    };
    document.addEventListener("mousedown", closeOnOutsideMouseDown);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("mousedown", closeOnOutsideMouseDown);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, []);

  const advanceWithFlash = useCallback((step: 1 | 2 | 3 | 4 | 5) => {
    if (!autoAdvance) return;
    setStepSuccess(true);
    if (advanceTimer.current !== null) window.clearTimeout(advanceTimer.current);
    advanceTimer.current = window.setTimeout(() => {
      setStepSuccess(false);
      setActiveStep(step);
      advanceTimer.current = null;
    }, 600);
  }, [autoAdvance]);

  useEffect(() => () => {
    if (advanceTimer.current !== null) window.clearTimeout(advanceTimer.current);
    if (nextBufferTimer.current !== null) window.clearTimeout(nextBufferTimer.current);
    if (executionCooldownTimer.current !== null) window.clearInterval(executionCooldownTimer.current);
  }, []);

  const goToNextStep = () => {
    if (nextBuffered || activeStep === 5) return;
    setActiveStep((step) => Math.min(5, step + 1) as 1 | 2 | 3 | 4 | 5);
    setNextBuffered(true);
    nextBufferTimer.current = window.setTimeout(() => {
      setNextBuffered(false);
      nextBufferTimer.current = null;
    }, 650);
  };

  useEffect(() => {
    let completedNewJob = false;
    for (const job of jobs) {
      const previous = previousMediaStatuses.current[job.id];
      if (previous && ["queued", "running", "processing"].includes(previous) && ["completed", "succeeded"].includes(job.status)) completedNewJob = true;
      previousMediaStatuses.current[job.id] = job.status;
    }
    if (completedNewJob && activeStep === 1) advanceWithFlash(2);
  }, [jobs, activeStep, advanceWithFlash]);

  useEffect(() => {
    for (const job of executionJobs) {
      const previous = previousExecutionStatuses.current[job.id];
      if (previous && ["queued", "preparing", "waiting_for_engine", "executing", "running"].includes(previous) && job.status === "completed") {
        advanceWithFlash(offlineRoughCutJobs.current.has(job.id) ? 4 : 5);
        offlineRoughCutJobs.current.delete(job.id);
      }
      previousExecutionStatuses.current[job.id] = job.status;
    }
  }, [executionJobs, advanceWithFlash]);
  const [pinnedScenes, setPinnedScenes] = useState<PinnedSceneNote[]>([]);
  const [pinnedTranscript, setPinnedTranscript] = useState<PinnedTranscriptNote[]>([]);
  const [segmentActions, setSegmentActions] = useState<Record<string, "keep" | "cut" | "mute">>({});

  const loadLibrary = useCallback(async () => {
    const b = await window.electronApi.getBackendStatus();
    const e = await window.electronApi.getEditingEngineStatus();
    setBackend(b);
    setEngine(e);
    const targetStillExists = Boolean(targetSequenceId && e.sequences?.some((item) => item.id === targetSequenceId));
    if (targetSequenceId && !targetStillExists) setTargetSequenceId(e.active_sequence_id ?? "");
    else if (!targetSequenceId && e.active_sequence_id) setTargetSequenceId(e.active_sequence_id);
    if (b.state !== "connected") return;

    const p = await window.electronApi.mediaRequest<Project[]>("/media/projects");
    setProjects(p);
    setError("");

    const [toolState, transcriptionState, visionState, editingState] = await Promise.all([
      window.electronApi.mediaRequest<{ ffmpeg: ToolState; ffprobe: ToolState }>("/media/tools"),
      window.electronApi.mediaRequest<TranscriptionConfig>("/media/transcription/config"),
      window.electronApi.mediaRequest<VisualConfig>("/media/visual/config"),
      window.electronApi.mediaRequest<EditingPlanConfig>("/media/editing-plan/config"),
    ]);
    setTools(toolState);
    setTranscriptionConfig(transcriptionState);
    setTranscriptionTask(transcriptionState.task === "translate" ? "translate" : "transcribe");
    setVisualConfig(visionState);
    setEditingPlanConfig(editingState);

    const active = p.find((item) => item.is_active)?.id ?? p[0]?.id;
    if (!projectId && active) setProjectId(active);
    const id = projectId || active;
    if (!id) return;

    try {
      const [execution, quality, link] = await Promise.all([
        window.electronApi.mediaRequest<ExecutionJob[]>(`/editing-engine/projects/${id}/jobs`),
        window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${id}/reports`),
        window.electronApi.mediaRequest<PremiereProjectLink>(`/editing-engine/projects/${id}/premiere-link`),
      ]);
      setExecutionJobs(execution);
      setQualityReports(quality);
      setPremiereProjectLink(link);
    } catch {
      setExecutionJobs([]);
      setQualityReports([]);
      setPremiereProjectLink(null);
    }

    const [a, j, planRequests, syncState] = await Promise.all([
      window.electronApi.mediaRequest<Asset[]>(`/media/projects/${id}/assets`),
      window.electronApi.mediaRequest<Job[]>(`/media/projects/${id}/jobs`),
      window.electronApi.mediaRequest<EditingRequest[]>(`/media/projects/${id}/editing-requests`),
      window.electronApi.mediaRequest<ProjectSync | null>(`/media/projects/${id}/sync`),
    ]);
    if (projectIdRef.current && projectIdRef.current !== id) return;
    setAssets(a);
    setJobs(j);
    setEditingRequests(planRequests);
    setProjectSync(syncState);

    const mostRecentRequest = [...planRequests].sort((left, right) =>
      (right.updated_at ?? right.created_at ?? "").localeCompare(left.updated_at ?? left.created_at ?? "") || right.id.localeCompare(left.id)
    )[0];
    if (!planRequests.some((item) => item.id === selectedEditingRequestId)) setSelectedEditingRequestId(mostRecentRequest?.id ?? "");
    const currentRequest = planRequests.find((item) => item.id === selectedEditingRequestId) ?? mostRecentRequest;
    const latestRevision = [...(currentRequest?.revisions ?? [])].reverse().find((revision) => revision.status === "completed" && revision.approval_status === "approved") ?? currentRequest?.revisions.at(-1);
    if (latestRevision?.status === "failed" && latestRevision.error) {
      setPlanGenerationFeedback(actionableError(new Error(latestRevision.error), "Generate editing plan"));
    } else if (latestRevision?.status === "completed" && latestRevision.plan) {
      setPlanGenerationFeedback("Plan generated. Review and validate it in Step 4.");
    }
    if (currentRequest && !currentRequest.revisions.some((item) => item.id === viewRevisionId)) {
      const preferredRevision = [...currentRequest.revisions].reverse().find((revision) => revision.status === "completed" && revision.approval_status === "approved") ?? currentRequest.revisions.at(-1);
      setViewRevisionId(preferredRevision?.id ?? "");
    }

    const selection = a.some((item) => item.id === selectedAssetId) ? selectedAssetId : (a[0]?.id ?? "");
    if (selection !== selectedAssetId) setSelectedAssetId(selection);

    const [nextTranscript, nextVisual] = selection
      ? await Promise.all([
          window.electronApi.mediaRequest<Transcript | null>(`/media/projects/${id}/assets/${selection}/transcript`),
          window.electronApi.mediaRequest<VisualAnalysis | null>(`/media/projects/${id}/assets/${selection}/visual-analysis`),
        ])
      : [null, null];
    setTranscript(nextTranscript);
    setVisualAnalysis(nextVisual);

    for (const item of a) {
      if (item.thumbnail_status === "ready" && !thumbs[item.id]) {
        const data = await window.electronApi.getThumbnail(item.id);
        if (data) setThumbs((current) => ({ ...current, [item.id]: data }));
      }
    }
  }, [projectId, thumbs, selectedAssetId, selectedEditingRequestId, viewRevisionId, targetSequenceId]);

  const loadLibraryRef = useRef(loadLibrary);
  loadLibraryRef.current = loadLibrary;
  const liveStateRef = useRef({ jobs, editingRequests, executionJobs, qualityReports, selectedAssetId, selectedEditingRequestId });
  liveStateRef.current = { jobs, editingRequests, executionJobs, qualityReports, selectedAssetId, selectedEditingRequestId };
  const refreshLiveStatus = useCallback(async () => {
    if (!projectId) return;
    const [b, e] = await Promise.all([
      window.electronApi.getBackendStatus(),
      window.electronApi.getEditingEngineStatus(),
    ]);
    setBackend(b);
    setEngine(e);
    if (b.state !== "connected") return;
    const state = liveStateRef.current;
    const active = (status: string) => ["queued", "processing", "running", "preparing", "waiting_for_engine", "executing", "paused", "verifying"].includes(status);
    const tasks: Promise<void>[] = [];
    const activeMediaJobs = state.jobs.filter((job) => active(job.status));
    if (activeMediaJobs.length) {
      tasks.push(window.electronApi.mediaRequest<Job[]>(`/media/projects/${projectId}/jobs`).then(async (items) => {
        setJobs(items);
        if (state.selectedAssetId && activeMediaJobs.some((job) => job.asset_id === state.selectedAssetId && job.kind === "transcription")) {
          const transcriptState = await window.electronApi.mediaRequest<Transcript | null>(`/media/projects/${projectId}/assets/${state.selectedAssetId}/transcript`);
          setTranscript(transcriptState);
        }
        if (state.selectedAssetId && activeMediaJobs.some((job) => job.asset_id === state.selectedAssetId && job.kind === "visual_analysis")) {
          const visualState = await window.electronApi.mediaRequest<VisualAnalysis | null>(`/media/projects/${projectId}/assets/${state.selectedAssetId}/visual-analysis`);
          setVisualAnalysis(visualState);
        }
      }));
    }
    if (state.editingRequests.some((request) => active(request.revisions.at(-1)?.status ?? ""))) {
      tasks.push(window.electronApi.mediaRequest<EditingRequest[]>(`/media/projects/${projectId}/editing-requests`).then((items) => {
        setEditingRequests(items);
        const latest = items.find((item) => item.id === state.selectedEditingRequestId)?.revisions.at(-1);
        if (latest?.status === "completed" && latest.plan) setPlanGenerationFeedback("Plan generated. Review and validate it in Step 4.");
        else if (latest?.status === "failed" && latest.error) setPlanGenerationFeedback(actionableError(new Error(latest.error), "Generate editing plan"));
      }));
    }
    if (state.executionJobs.some((job) => active(job.status))) {
      tasks.push(window.electronApi.mediaRequest<ExecutionJob[]>(`/editing-engine/projects/${projectId}/jobs`).then((items) => {
        setExecutionJobs(items);
        const latest = items[0];
        if (latest?.status === "completed") {
          const placements = latest.operations.filter((operation) => operation.kind === "clip_place" && operation.status === "succeeded");
          const end = placements.reduce((value, operation) => Math.max(value, Number(operation.result?.timeline_end_seconds ?? 0)), 0);
          setExecutionSummary(`Placed ${placements.length} clip${placements.length === 1 ? "" : "s"} on ${e.active_sequence_name ?? "the selected sequence"}${end > 0 ? ` · ${timecode(end)}` : ""}.`);
          setStep4Error("");
        } else if (latest?.status === "failed" && latest.error) {
          setStep4Error(actionableError(new Error(latest.error), "Execute approved plan in Premiere"));
          setExecutionSummary("");
        }
      }));
    }
    if (state.qualityReports.some((report) => active(report.status))) {
      tasks.push(window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${projectId}/reports`).then(setQualityReports));
    }
    await Promise.all(tasks);
  }, [projectId]);
  const liveRefreshRef = useRef(refreshLiveStatus);
  liveRefreshRef.current = refreshLiveStatus;

  useEffect(() => {
    if (!visualSearch.trim() || !projectId) {
      setVisualSearchResults([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void window.electronApi
        .mediaRequest<VisualSearchResult[]>(`/media/projects/${projectId}/visual-search?q=${encodeURIComponent(visualSearch)}`)
        .then((value) => {
          if (!cancelled) setVisualSearchResults(value);
        })
        .catch((err) => {
          if (!cancelled) setError(err instanceof Error ? err.message : "Visual search failed.");
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [visualSearch, projectId]);

  useEffect(() => {
    if (!projectId || !visualAnalysis) return;
    for (const scene of visualAnalysis.scenes) {
      const key = `${selectedAssetId}:${scene.scene_index}`;
      if (!visualFrames[key]) {
        void window.electronApi.getVisualFrame(projectId, selectedAssetId, scene.scene_index).then((data) => {
          if (data) setVisualFrames((current) => ({ ...current, [key]: data }));
        });
      }
    }
  }, [projectId, selectedAssetId, visualAnalysis, visualFrames]);

  useEffect(() => {
    let active = true;
    void loadLibraryRef.current().catch((err) => {
      if (active && backend.state === "connected") setError(err instanceof Error ? err.message : "Could not load project media.");
    });
    return () => { active = false; };
  }, [projectId, backend.state]);

  useEffect(() => {
    let active = true;
    let timer = 0;
    let polling = false;
    const poll = async () => {
      if (polling) return;
      polling = true;
      try { await liveRefreshRef.current(); } catch { /* Keep transient polling failures out of the main UI. */ }
      finally {
        polling = false;
        if (active) timer = window.setTimeout(() => void poll(), 5000);
      }
    };
    timer = window.setTimeout(() => void poll(), 5000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [projectId]);

  const choose = async (mode: "files" | "folder") => {
    setError("");
    try {
      const paths = await window.electronApi.selectMedia(mode);
      if (!paths.length || !projectId) return;
      const result = await window.electronApi.mediaRequest<{ imported: string[]; errors: { path: string; error: string }[] }>(
        `/media/projects/${projectId}/import`,
        "POST",
        { paths }
      );
      if (result.errors.length) {
        setError(result.errors.map((item) => `${item.path}: ${item.error}`).join("\n"));
      }
      await loadLibrary();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Media import failed.");
    }
  };

  const addProject = async () => {
    const name = window.prompt("Project name");
    if (!name?.trim()) return;
    try {
      const p = await window.electronApi.mediaRequest<Project>("/media/projects", "POST", { name });
      setProjectId(p.id);
      setPinnedScenes([]);
      await loadLibrary();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create project.");
    }
  };

  const selectProject = async (id: string) => {
    setError("");
    setJobs([]);
    setAssets([]);
    setExecutionJobs([]);
    setQualityReports([]);
    setProjectSync(null);
    setTargetSequenceId("");
    setTranscript(null);
    setVisualAnalysis(null);
    setProjectId(id);
    setSelectedEditingRequestId("");
    setViewRevisionId("");
    setCompareRevisionId("");
    setPinnedScenes([]);
    try {
      await window.electronApi.mediaRequest(`/media/projects/${id}/activate`, "POST");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open project.");
    }
  };

  const retry = useCallback(async (id: string) => {
    if (!projectId || !jobs.some((job) => job.id === id)) return;
    const requestProjectId = projectId;
    setError("");
    try {
      await window.electronApi.mediaRequest(`/media/jobs/${id}/retry`, "POST");
      const refreshed = await window.electronApi.mediaRequest<Job[]>(`/media/projects/${requestProjectId}/jobs`);
      if (projectIdRef.current === requestProjectId) setJobs(refreshed);
    } catch (err) {
      if (projectIdRef.current === requestProjectId) setError(err instanceof Error ? err.message : "Retry failed.");
    }
  }, [projectId, jobs]);

  const removeJob = async (id: string) => {
    if (!projectId) return;
    const requestProjectId = projectId;
    if (!jobs.some((job) => job.id === id)) return;
    setError("");
    try {
      await window.electronApi.mediaRequest(`/media/projects/${requestProjectId}/jobs/${id}`, "DELETE");
      const refreshed = await window.electronApi.mediaRequest<Job[]>(`/media/projects/${requestProjectId}/jobs`);
      if (projectIdRef.current === requestProjectId) setJobs(refreshed);
    } catch (err) {
      if (projectIdRef.current !== requestProjectId) return;
      const refreshed = await window.electronApi.mediaRequest<Job[]>(`/media/projects/${requestProjectId}/jobs`).catch(() => null);
      if (refreshed && !refreshed.some((job) => job.id === id)) {
        setJobs(refreshed);
        return;
      }
      setError(err instanceof Error ? err.message : "Could not remove the finished job.");
    }
  };

  const startTranscription = async () => {
    if (!projectId || !selectedAssetId) return;
    setError("");
    try {
      await window.electronApi.mediaRequest(`/media/projects/${projectId}/assets/${selectedAssetId}/transcribe?mode=${diarizationMode}&task=${transcriptionTask}`, "POST");
      setJobs(await window.electronApi.mediaRequest<Job[]>(`/media/projects/${projectId}/jobs`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start transcription.");
    }
  };

  const exportTranscriptSrt = async () => {
    if (!projectId || !selectedAssetId || transcript?.status !== "completed") return;
    setError("");
    try {
      const result = await window.electronApi.mediaRequest<{ filename: string; content: string; encoding: string }>(`/media/projects/${projectId}/assets/${selectedAssetId}/transcript.srt`);
      const blob = new Blob([result.content], { type: "application/x-subrip;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = result.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not export the SRT subtitles.");
    }
  };

  const startVisualAnalysis = useCallback(async () => {
    if (!projectId || !selectedAssetId) return;
    setError("");
    try {
      await window.electronApi.mediaRequest(`/media/projects/${projectId}/assets/${selectedAssetId}/visual-analysis`, "POST");
      setJobs(await window.electronApi.mediaRequest<Job[]>(`/media/projects/${projectId}/jobs`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start visual analysis.");
    }
  }, [projectId, selectedAssetId]);

  const selectAsset = useCallback((assetId: string) => setSelectedAssetId(assetId), []);

  const generateEditingPlan = async () => {
    if (!projectId) return;
    setPlanGenerationBusy(true);
    setPlanGenerationFeedback("");
    setError("");
    try {
      const result = await window.electronApi.mediaRequest<{ request: EditingRequest; revision: PlanRevision }>(
        `/media/projects/${projectId}/editing-requests`,
        "POST",
        { instruction: editingInstruction, asset_ids: selectedMediaOnly ? [selectedAssetId] : undefined }
      );
      setSelectedEditingRequestId(result.request.id);
      setViewRevisionId(result.revision.id);
      setEditingRequests((current) => [result.request, ...current.filter((item) => item.id !== result.request.id)]);
      setPlanGenerationFeedback("Plan request queued. The result and any issue will appear here when processing finishes.");
      advanceWithFlash(4);
    } catch (err) {
      setPlanGenerationFeedback(actionableError(err, "Generate editing plan"));
    } finally {
      setPlanGenerationBusy(false);
    }
  };

  const reviseEditingPlan = async () => {
    if (!projectId || !selectedEditingRequestId) return;
    setError("");
    try {
      const result = await window.electronApi.mediaRequest<{ revision: PlanRevision }>(
        `/media/projects/${projectId}/editing-requests/${selectedEditingRequestId}/revisions`,
        "POST",
        { instruction: revisionInstruction }
      );
      setViewRevisionId(result.revision.id);
      setRevisionInstruction("");
      setEditingRequests(await window.electronApi.mediaRequest<EditingRequest[]>(`/media/projects/${projectId}/editing-requests`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revise the editing plan.");
    }
  };

  const approvePlan = async (revisionId: string) => {
    if (!projectId || !selectedEditingRequestId) return;
    try {
      await window.electronApi.mediaRequest(
        `/media/projects/${projectId}/editing-requests/${selectedEditingRequestId}/revisions/${revisionId}/approve`,
        "POST"
      );
      setEditingRequests(await window.electronApi.mediaRequest<EditingRequest[]>(`/media/projects/${projectId}/editing-requests`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not approve this plan.");
    }
  };

  const executePlan = async (revisionId: string, introAssetId?: string, outroAssetId?: string) => {
    if (executionLock.current) return;
    executionLock.current = true;
    setStep4Error("");
    setExecutionSummary("");
    setExecutionBusy(true);
    try {
      const job = await window.electronApi.mediaRequest<ExecutionJob>(`/editing-engine/plans/${revisionId}/execute`, "POST", { target_sequence_id: targetSequenceId || null, force_replace: forceRePlace, intro_asset_id: introAssetId ?? null, outro_asset_id: outroAssetId ?? null });
      setExecutionSummary(`${forceRePlace ? "Force re-place queued" : "Execution queued"} · ${job.operations.length} Premiere operations.`);
      setExecutionJobs((current) => [job, ...current.filter((item) => item.id !== job.id)]);
    } catch (err) {
      setStep4Error(actionableError(err, "Execute approved plan in Premiere"));
    } finally {
      setExecutionBusy(false);
      let remaining = 3;
      setExecutionCooldownSeconds(remaining);
      if (executionCooldownTimer.current !== null) window.clearInterval(executionCooldownTimer.current);
      executionCooldownTimer.current = window.setInterval(() => {
        remaining -= 1;
        setExecutionCooldownSeconds(Math.max(0, remaining));
        if (remaining <= 0) {
          if (executionCooldownTimer.current !== null) window.clearInterval(executionCooldownTimer.current);
          executionCooldownTimer.current = null;
          executionLock.current = false;
        }
      }, 1000);
    }
  };

  const autoRenderPlan = async (revisionId: string, settings: Record<string, unknown>) => {
    if (!projectId) throw new Error("Choose a project before starting a local render.");
    const started = await window.electronApi.mediaRequest<{ job_id: string }>(`/media/projects/${projectId}/render-reel`, "POST", { revision_id: revisionId, ...settings });
    for (let attempt = 0; attempt < 3600; attempt += 1) {
      const status = await window.electronApi.mediaRequest<{ status: string; output_path: string | null; duration_s: number | null; warnings: string[]; summary?: { original_duration_s: number; final_duration_s: number; cut_seconds: number; pause_cut_seconds: number; muted_segments_count: number }; error: string | null }>(`/media/projects/${projectId}/render-reel/${started.job_id}`);
      if (status.status === "completed" && status.output_path && status.duration_s !== null) return { output_path: status.output_path, duration_s: status.duration_s, warnings: status.warnings ?? [], summary: status.summary };
      if (status.status === "failed") throw new Error(status.error || "FFmpeg could not finish this render.");
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
    throw new Error("The render is still running. Check the output folder again in a few minutes.");
  };

  const manualRenderReel = async (clips: { source_media_id: string; start_s: number; end_s: number }[], settings: Record<string, unknown>) => {
    if (!projectId) throw new Error("Choose a project before starting a local render.");
    const started = await window.electronApi.mediaRequest<{ job_id: string }>(`/media/projects/${projectId}/render-reel`, "POST", { clips, ...settings });
    for (let attempt = 0; attempt < 3600; attempt += 1) {
      const status = await window.electronApi.mediaRequest<{ status: string; output_path: string | null; duration_s: number | null; warnings: string[]; summary?: { original_duration_s: number; final_duration_s: number; cut_seconds: number; pause_cut_seconds: number; muted_segments_count: number }; error: string | null }>(`/media/projects/${projectId}/render-reel/${started.job_id}`);
      if (status.status === "completed" && status.output_path && status.duration_s !== null) return { output_path: status.output_path, duration_s: status.duration_s, warnings: status.warnings ?? [], summary: status.summary };
      if (status.status === "failed") throw new Error(status.error || "FFmpeg could not finish this render.");
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
    throw new Error("The render is still running. Check the output folder again in a few minutes.");
  };

  const linkPremiereProject = async () => {
    if (!projectId) return;
    try {
      const link = await window.electronApi.mediaRequest<PremiereProjectLink>(`/editing-engine/projects/${projectId}/premiere-link`, "POST");
      setPremiereProjectLink(link);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not link the active Premiere project.");
    }
  };

  const cancelExecution = async (jobId: string) => {
    try {
      await window.electronApi.mediaRequest(`/editing-engine/jobs/${jobId}/cancel`, "POST");
      setExecutionJobs(await window.electronApi.mediaRequest<ExecutionJob[]>(`/editing-engine/projects/${projectId}/jobs`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel execution job.");
    }
  };

  const clearExecutionHistory = async () => {
    if (!projectId || clearingExecutionHistory) return;
    setClearingExecutionHistory(true);
    setExecutionHistoryFeedback("");
    try {
      await window.electronApi.mediaRequest(`/editing-engine/projects/${projectId}/jobs/history`, "DELETE");
      setExecutionJobs(await window.electronApi.mediaRequest<ExecutionJob[]>(`/editing-engine/projects/${projectId}/jobs`));
      setExecutionHistoryFeedback("History cleared.");
    } catch (err) {
      setExecutionHistoryFeedback(actionableError(err, "Clear history"));
    } finally { setClearingExecutionHistory(false); }
  };

  const reviewExport = async (reportId: string) => {
    try {
      await window.electronApi.mediaRequest(`/quality/reports/${reportId}/reviews`, "POST", undefined, 300000);
      setQualityReports(await window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${projectId}/reports`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI quality review failed.");
    }
  };

  const requestQualityRevision = async (report: QualityReport) => {
    const selected = (qualityIssueSelection[report.id] ?? [])
      .map((key) => report.report?.issues.find((issue) => `${issue.name}:${issue.timestamp_seconds ?? ""}` === key))
      .filter((item): item is QualityIssue => Boolean(item));
    const reason = [
      qualityRevisionText[report.id]?.trim(),
      ...selected.map((issue) => `Address ${issue.name}: ${issue.message}`),
    ]
      .filter(Boolean)
      .join("\n")
      .slice(0, 4000);
    if (!reason) return;
    try {
      await window.electronApi.mediaRequest(`/quality/reports/${report.id}/request-revision`, "POST", { reason });
      setQualityRevisionText((current) => ({ ...current, [report.id]: "" }));
      setQualityIssueSelection((current) => ({ ...current, [report.id]: [] }));
      setQualityReports(await window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${projectId}/reports`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not request a revised plan.");
    }
  };

  const approveQuality = async (reportId: string) => {
    try {
      await window.electronApi.mediaRequest(`/quality/reports/${reportId}/approve`, "POST");
      setQualityReports(await window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${projectId}/reports`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not approve verified export.");
    }
  };

  const deliverQuality = async (reportId: string) => {
    try {
      await window.electronApi.mediaRequest(`/quality/reports/${reportId}/deliver`, "POST");
      setQualityReports(await window.electronApi.mediaRequest<QualityReport[]>(`/quality/projects/${projectId}/reports`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not mark export delivered.");
    }
  };

  const togglePinScene = useCallback((scene: PinnedSceneNote) => {
    setPinnedScenes((current) =>
      current.some((item) => item.id === scene.id)
        ? current.filter((item) => item.id !== scene.id)
        : [...current, scene]
    );
  }, []);
  const pinnedSceneIds = useMemo(() => pinnedScenes.map((scene) => scene.id), [pinnedScenes]);

  const togglePinTranscript = (note: PinnedTranscriptNote) => {
    setPinnedTranscript((current) => current.some((item) => item.id === note.id)
      ? current.filter((item) => item.id !== note.id)
      : [...current, note]);
  };

  const removeAsset = async (asset: Asset) => {
    if (!projectId) return;
    setError("");
    try {
      await window.electronApi.mediaRequest(`/media/projects/${projectId}/assets/${asset.id}`, "DELETE");
      if (selectedAssetId === asset.id) {
        setSelectedAssetId("");
        setTranscript(null);
        setVisualAnalysis(null);
      }
      setPinnedScenes((current) => current.filter((item) => !item.id.startsWith(`${asset.id}:`)));
      setPinnedTranscript((current) => current.filter((item) => !item.id.startsWith(`${asset.id}:`)));
      await loadLibrary();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove media from this project.");
    }
  };

  const selectedTranscriptionJob = jobs.find((job) => job.asset_id === selectedAssetId && job.kind === "transcription");
  const selectedVisualJob = jobs.find((job) => job.asset_id === selectedAssetId && job.kind === "visual_analysis");
  const selectedAsset = assets.find((item) => item.id === selectedAssetId);
  const selectedAudioOnly = Boolean(selectedAsset && (selectedAsset.media_kind === "audio" || /\.(?:wav|mp3|m4a|aac|flac|ogg)$/i.test(selectedAsset.filename)));
  useEffect(() => {
    if (selectedAudioOnly && selectedMediaOnly) setSelectedMediaOnly(false);
  }, [selectedAudioOnly, selectedMediaOnly]);
  const selectedHasKeyframes =
    selectedAsset?.analysis_results.scene_detection?.status === "complete" &&
    selectedAsset.analysis_results.keyframe_extraction?.status === "complete";
  const mostRecentEditingRequest = [...editingRequests].sort((left, right) =>
    (right.updated_at ?? right.created_at ?? "").localeCompare(left.updated_at ?? left.created_at ?? "") || right.id.localeCompare(left.id)
  )[0];
  const selectedEditingRequest = editingRequests.find((item) => item.id === selectedEditingRequestId) ?? mostRecentEditingRequest;
  const selectedPlanRevision =
    selectedEditingRequest?.revisions.find((item) => item.id === viewRevisionId) ??
    selectedEditingRequest?.revisions.at(-1) ??
    null;
  const latestPlanRevision = selectedEditingRequest?.revisions.at(-1) ?? null;
  const compareRevision =
    compareRevisionId !== selectedPlanRevision?.id
      ? (selectedEditingRequest?.revisions.find((item) => item.id === compareRevisionId) ?? null)
      : null;

  const activeJobs = jobs.filter((job) => job.status === "running" || job.status === "queued" || job.status === "failed" || job.status === "partial");
  const oldJobs = jobs.filter((job) => ["succeeded", "completed", "cancelled"].includes(job.status));
  const openAiReady = Boolean(editingPlanConfig?.configured);
  const hasGenerationContext = Boolean(transcript?.status === "completed" || visualAnalysis?.status === "completed") || assets.some((asset) => Object.values(asset.analysis_results ?? {}).some((result) => result.status === "complete"));
  const canGeneratePlan = openAiReady && hasGenerationContext;
  const bridgeLabel = engine.engine === "premiere_cep" ? "CEP" : "UXP";
  const workflowIconPaths = ["M3 7h6l2 2h10v9H3z", "M5 8h13l-2-3M19 16H6l2 3", "M6 4h9l3 3v13H6zM9 11h6M9 14h6M9 17h4", "M4 5h16v14H4zM10 9l5 3-5 3z", "m5 12 4 4L19 6"];
  return (
    <main className={`app-shell ${stepSuccess ? "step-success-flash" : ""}`} data-active-step={activeStep}>
      <div className="app-titlebar">
        <span className="titlebar-brand"><svg className="pod-logo" viewBox="0 0 28 28" aria-hidden="true"><rect x="1" y="1" width="26" height="26" rx="8" fill="rgba(124,107,242,.18)" stroke="rgba(141,126,247,.55)"/><path d="M6 15h2l1.5-4 2.5 8 2-6 1.5 3H17M19 10l4 4-4 4z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/></svg><strong>ThePodProduction</strong></span>
        <div className="titlebar-controls" aria-label="Window controls">
          <button type="button" className="window-control" aria-label="Minimize window" onClick={() => void window.electronApi.controlWindow("minimize")}><svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h8" /></svg></button>
          <button type="button" className="window-control" aria-label="Maximize window" onClick={() => void window.electronApi.controlWindow("toggle-maximize")}><svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2.25" y="2.25" width="7.5" height="7.5" rx=".8" /></svg></button>
          <button type="button" className="window-control titlebar-close" aria-label="Close window" onClick={() => void window.electronApi.controlWindow("close")}><svg viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6M9 3 3 9" /></svg></button>
        </div>
      </div>
      <section className="content">
        <header className="studio-header">
          <div className="studio-project"><span>/</span><select aria-label="Current project" value={projectId} onChange={(event) => void selectProject(event.target.value)}>{projects.map((project) => <option value={project.id} key={project.id}>{project.name}</option>)}</select><button type="button" className="tiny secondary" onClick={() => void addProject()}>New project</button></div>
          <div className={`connection-pill ${engine.connected ? "is-online" : "is-offline"}`} aria-live="polite"><i className="status-dot" />{engine.connected ? `Premiere · ${engine.project_name ?? "Project.prproj"}` : "Premiere Disconnected"}</div>
          <details className="settings-drawer" ref={settingsDrawerRef}><summary aria-label="Settings and warnings" title="Settings and warnings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z"/><path d="m19.4 13.5 1.1.9-1.1 1.9-1.3-.5a7.7 7.7 0 0 1-1.7 1l-.2 1.4h-2.2l-.4-1.3a7.5 7.5 0 0 1-2-.1l-.7 1.2-2-1 .4-1.4a7 7 0 0 1-1.3-1.5l-1.4.1-.6-2.1 1.2-.7a7.5 7.5 0 0 1 .1-2l-1.1-.8 1-2 1.4.4a7.1 7.1 0 0 1 1.6-1.2l-.1-1.4 2.1-.6.8 1.2a7 7 0 0 1 2 .1l.8-1.1 2 1-.4 1.4a7 7 0 0 1 1.2 1.6l1.4-.1.6 2.1-1.2.8a7 7 0 0 1-.1 1.9Z"/></svg></summary><div className="settings-drawer-body"><label className="auto-advance-setting"><input type="checkbox" checked={autoAdvance} onChange={(event) => { setAutoAdvance(event.target.checked); localStorage.setItem("thepod-auto-advance", String(event.target.checked)); }} /> Auto-Advance After Successful Steps</label><div className="status-row"><div className="status-card connected"><span className="status-dot"/><div><span className="status-label">Desktop app</span><strong>Operational</strong></div></div><div className={`status-card ${backend.state}`}><span className="status-dot"/><div><span className="status-label">Python backend</span><strong>{backend.state === "connected" ? `${backend.service} v${backend.version}` : backend.state === "starting" ? "Starting…" : backend.message}</strong></div></div><div className={`status-card ${openAiReady ? "connected" : "warning"}`}><span className="status-dot"/><div><span className="status-label">AI provider</span><strong>{openAiReady ? `OpenAI · ${editingPlanConfig?.model}` : "Plan Generation Optional"}</strong></div></div></div><details className="integration-details"><summary>Premiere and environment details</summary><p>{engine.message}</p><p>FFmpeg {tools?.ffmpeg.version ?? (tools?.ffmpeg.available ? "ready" : tools?.ffmpeg.error ?? "missing")} · FFprobe {tools?.ffprobe.version ?? (tools?.ffprobe.available ? "ready" : tools?.ffprobe.error ?? "missing")}</p></details>{workspaceResetError && <ErrorNotice message={workspaceResetError} compact />}<button type="button" className="tiny secondary" onClick={() => void resetWorkspace()} disabled={workspaceResetBusy}>{workspaceResetBusy ? "Resetting workspace…" : "Reset workspace"}</button></div></details>
        </header>

        <div className="status-row legacy-status-row">
          <div className="status-card connected">
            <span className="status-dot" />
            <div>
              <span className="status-label">Desktop App</span>
              <strong>Operational</strong>
            </div>
          </div>
          <div className={`status-card ${backend.state}`}>
            <span className="status-dot" />
            <div>
              <span className="status-label">Python Backend</span>
              <strong>
                {backend.state === "connected"
                  ? `${backend.service} v${backend.version}`
                  : backend.state === "starting"
                    ? "Starting…"
                    : backend.message}
              </strong>
            </div>
          </div>
          <div className={`status-card ${engine.connected ? "connected" : "disconnected"}`}>
            <span className="status-dot" />
            <div>
              <span className="status-label">Premiere Pro Bridge</span>
              <strong>
                {engine.connected
                  ? `${bridgeLabel} ${engine.plugin_version ?? ""} · Premiere ${engine.version ?? "unknown"}`
                  : "Disconnected · Open Premiere panel"}
              </strong>
            </div>
          </div>
          <div className={`status-card ${openAiReady ? "connected" : "warning"}`}>
            <span className="status-dot" />
            <div>
              <span className="status-label">AI Provider</span>
              <strong>{openAiReady ? `OpenAI · ${editingPlanConfig?.model}` : "API key not set (optional for CEP)"}</strong>
            </div>
          </div>
        </div>

        <nav className="workflow-nav" aria-label="Editing workflow">
          <span className="workflow-progress" style={{ width: `${(activeStep - 1) * 25}%` }} />
          {(["Media", "Sync & Switch", "Transcript & Plan", "Premiere", "Review"] as const).map((label, index) => {
            const step = (index + 1) as 1 | 2 | 3 | 4 | 5;
            const complete = [assets.length > 0, Boolean(projectSync), editingRequests.length > 0, engine.connected, qualityReports.length > 0][index];
            return <button type="button" key={label} aria-current={activeStep === step ? "step" : undefined} className={`${activeStep === step ? "active" : ""} ${complete ? "is-complete" : ""}`} onClick={() => setActiveStep(step)}><span>{complete ? "✓" : step}</span><svg className="workflow-step-icon" viewBox="0 0 24 24" aria-hidden="true"><path d={workflowIconPaths[index]} /></svg>{label}</button>;
          })}
        </nav>

        {activeStep === 3 && <nav className="step3-subnav" aria-label="Transcript and prompt workspace">
          <button type="button" className={step3Tab === "transcript" ? "active transcript-tab" : "transcript-tab"} onClick={() => setStep3Tab("transcript")}><span>01</span><strong>Transcript &amp; Pause Analysis</strong><small>Review Speech, Timing, And Scenes</small></button>
          <button type="button" className={step3Tab === "prompt" ? "active prompt-tab" : "prompt-tab"} onClick={() => setStep3Tab("prompt")}><span>02</span><strong>Guided Prompt Builder</strong><small>Choose Format, Pacing, And Edit Options</small></button>
        </nav>}

        <details className="integration-details">
          <summary>
            <span>Premiere Pro &amp; environment details</span>
            <span className={`connection-pill ${engine.connected ? "is-online" : "is-offline"}`}>
              {engine.connected
                ? `Connected to ${engine.project_name ?? "Premiere project"} (${bridgeLabel})`
                : "Premiere disconnected"}
            </span>
          </summary>
          <div className="integration-body">
            <div className="detail-grid">
              <div>
                <small>Bridge status</small>
                <strong>{engine.message}</strong>
              </div>
              <div>
                <small>Active Premiere project</small>
                <strong>{engine.project_name ? `${engine.project_name}` : "None connected"}</strong>
              </div>
              <div>
                <small>Reported capabilities</small>
                <strong>{engine.capabilities?.join(", ") || "None reported"}</strong>
              </div>
              <div>
                <small>Local media tools</small>
                <strong>
                  FFmpeg {tools?.ffmpeg.version ?? (tools?.ffmpeg.available ? "ready" : tools?.ffmpeg.error ?? "missing")} · FFprobe {tools?.ffprobe.version ?? (tools?.ffprobe.available ? "ready" : tools?.ffprobe.error ?? "missing")}
                </strong>
              </div>
            </div>
            <p className="editing-sources">
              <strong>Setup (Premiere Pro 2023+ / CEP):</strong> Extension <code>premiere-cep/</code> is linked with{" "}
              <code>PlayerDebugMode=1</code> for <code>CSXS.11</code>. Open <strong>Window → Extensions → ThePodProduction (CEP)</strong> and press <strong>Connect</strong>. (DevTools console: <code>http://127.0.0.1:8088</code>; backend: <code>http://127.0.0.1:8008</code>; isolated UXP plugin stays in <code>premiere-uxp/</code>.)
            </p>
          </div>
        </details>

        {backend.state === "starting" && (
          <p className="callout info">Starting local FastAPI backend… this usually takes 1–3 seconds.</p>
        )}
        {error && <ErrorNotice message={error} />}

        <section className={`library ${step3Tab === "prompt" ? "step3-prompt-view" : "step3-transcript-view"}`} id="media-step">
          <header className="library-header import-dropzone">
            <div>
              <p className="eyebrow">STEP 1 · PROJECT MEDIA</p>
              <h2>Add your footage</h2>
              <p className="section-help">
                Import video or audio files from your computer. Local FFmpeg extracts metadata, thumbnails, scene keyframes, and silence intervals automatically.
              </p>
            </div>
            <div className="header-actions">
              <button type="button" onClick={() => void choose("files")}>
                + Import media
              </button>
              <button type="button" className="secondary" onClick={() => void choose("folder")}>
                Import folder
              </button>
            </div>
          </header>

          {tools && (
            <p className="tool-status">
              {assets.length} media item{assets.length === 1 ? "" : "s"} · FFmpeg {tools.ffmpeg.available ? "ready" : "unavailable"} · FFprobe {tools.ffprobe.available ? "ready" : "unavailable"}
            </p>
          )}

          {activeJobs.length > 0 && (
            <div className="jobs">
              {activeJobs.map((job) => (
                <div className="job-card" key={job.id}>
                  <div className="job">
                    <span>
                      <strong>{job.filename}</strong> · {job.status === "failed" ? "Failed" : job.stage.toLowerCase() === job.status.toLowerCase() ? job.status : `${job.stage} · ${job.status}`}
                      {job.attempts ? ` · Attempt ${job.attempts}` : ""}
                      {["running", "processing"].includes(job.status) && <span className="inline-spinner" aria-label="Job running" />}
                    </span>
                    {job.progress_known && (!(["queued", "running", "processing"].includes(job.status)) || job.progress > 0) ? (
                      <>
                        <progress value={job.progress} max="100" />
                      </>
                    ) : ["queued", "running", "processing"].includes(job.status) ? (
                      <>
                        <div className="job-progress-indeterminate" role="progressbar" aria-label={`${job.stage} in progress`} aria-valuetext={job.stage}>
                          <span />
                        </div>
                      </>
                    ) : (
                      <>
                        <span>{job.status === "queued" ? "Waiting…" : ["running", "processing"].includes(job.status) ? "Processing…" : job.status === "failed" ? "Review Error" : job.status === "partial" ? "Partially Complete" : job.status}</span>
                        <b>{["running", "processing", "queued"].includes(job.status) ? "—" : ""}</b>
                      </>
                    )}
                  </div>
                  {job.completed_stages.length > 0 && <small>Completed: {job.completed_stages.join(", ")}</small>}
                  {job.error && <ErrorNotice message={job.error} compact />}
                  {(job.status === "failed" || job.status === "partial") && <div className="job-actions">
                    <button type="button" className="tiny" onClick={() => void retry(job.id)}>Retry job</button>
                    <button type="button" className="tiny secondary" onClick={() => void removeJob(job.id)}>Remove job</button>
                  </div>}
                </div>
              ))}
              {oldJobs.length > 0 && <details className="job-history"><summary>Finished jobs ({oldJobs.length})</summary>{oldJobs.map((job) => <article className="job-card finished-job" key={job.id}><span><strong>{job.filename}</strong> · {job.stage} · {job.status}</span><button type="button" className="tiny secondary" onClick={() => void removeJob(job.id)}>Remove job</button></article>)}</details>}
            </div>
          )}

          {assets.length === 0 ? (
            <div className="empty">
              <strong>No media imported yet</strong>
              <span>Click <strong>+ Import media</strong> or <strong>Import folder</strong> to add footage to this project.</span>
            </div>
          ) : (
            <div className="asset-list">
              {assets.map((asset) => {
                const metadata = asset.metadata ?? {};
                const statuses = Object.entries(asset.analysis_results).map(([name, value]) => ({
                  name,
                  status: value.status,
                }));
                const isSelected = selectedAssetId === asset.id;
                return (
                  <article className={`asset ${isSelected ? "selected" : ""}`} key={asset.id}>
                    <div className={`thumb ${asset.media_kind === "audio" ? "audio-thumb" : ""}`}>
                      {thumbs[asset.id] ? <img src={thumbs[asset.id]} alt={asset.filename} /> : asset.media_kind === "audio" ? <svg viewBox="0 0 24 24" aria-label="Audio recording"><path d="M12 3v11m0 0a3 3 0 1 1-3 3m3-3a3 3 0 1 0 3 3M5 10v4m14-4v4M2 11v2m20-2v2"/></svg> : <span>VIDEO</span>}
                    </div>
                    <div className="asset-info">
                      <h3>{asset.filename}</h3>
                      <p className="path" title={asset.original_path}>
                        {asset.original_path}
                      </p>
                      <details className="technical-details"><summary>Details</summary><div className="metadata">
                        <span>{fmt(metadata.format)}</span>
                        <span>
                          {fmt(metadata.width)} × {fmt(metadata.height)}
                        </span>
                        <span>{fmt(metadata.frame_rate)} fps</span>
                        <span>{fmt(metadata.duration)} sec</span>
                        <span>{formatBytes(asset.file_size)}</span>
                        <span>V: {fmt(metadata.video_codec)}</span>
                        <span>
                          A: {fmt(metadata.audio_codec)} · {fmt(metadata.audio_channels)} ch
                        </span>
                      </div>{statuses.length > 0 && <div className="analysis-results">{statuses.map((item) => <span key={item.name} className={item.status === "complete" ? "ok" : ""}>{item.name.replaceAll("_", " ")}: {item.status}</span>)}</div>}</details>
                      {asset.media_kind === "audio" || metadata.has_audio ? <button type="button" className={`tiny ${isSelected && asset.media_kind === "audio" ? "accent-active" : "secondary"} transcript-select`} onClick={() => { setSelectedAssetId(asset.id); setTranscriptSearch(""); }}>
                        {isSelected && asset.media_kind === "audio" ? "Selected for transcript ✓" : "Select for transcript"}
                      </button> : null}
                      {asset.media_kind === "video" && <button type="button" className={`tiny ${isSelected ? "accent-active" : "secondary"} transcript-select`} onClick={() => { setSelectedAssetId(asset.id); setTranscriptSearch(""); }}>
                        {isSelected ? "Inspecting scenes ✓" : "Inspect scenes"}
                      </button>}
                      <button type="button" className="tiny secondary" onClick={() => void removeAsset(asset)}>
                        Remove from project
                      </button>
                    </div>
                    <div className="asset-status">
                      <span className={`badge ${asset.analysis_status === "complete" ? "complete" : asset.analysis_status}`}>{asset.analysis_status === "complete" ? "Ready" : asset.analysis_status.replaceAll("_", " ")}</span>
                      {asset.thumbnail_error && <small title={asset.thumbnail_error}>Thumbnail: {asset.thumbnail_error}</small>}
                      {asset.processing_error && <small title={asset.processing_error}>{asset.processing_error}</small>}
                    </div>
                  </article>
                );
              })}
            </div>
          )}

        <SyncPanel projectId={projectId} assets={assets} speakerIds={transcript?.speakers ?? []} tightenPauses={tightenDetectedPauses} onTightenPausesChange={setTightenDetectedPauses} onResultChange={setProjectSync} onSyncComplete={() => advanceWithFlash(3)} onRoughCutQueued={(job) => { offlineRoughCutJobs.current.add(job.id); setExecutionJobs((current) => [job, ...current.filter((item) => item.id !== job.id)]); }} />
          {activeStep === 2 && assets.length < 2 && <div className="step-empty"><strong>Add at least two sources to sync</strong><span>Go to Media and import the master audio plus one or more camera recordings.</span></div>}
          {activeStep === 3 && !selectedAssetId && <div className="step-empty"><strong>Choose a source to review</strong><span>Go to Media and select an audio file for transcript, or a camera video for scene inspection.</span></div>}
          {activeStep === 4 && !selectedPlanRevision && <div className="step-empty"><strong>No editing plan is ready</strong><span>Build and generate a plan in Transcript &amp; Plan, then approve it to prepare Premiere execution.</span></div>}
          {activeStep === 5 && qualityReports.length === 0 && <div className="step-empty"><strong>No export to review yet</strong><span>Execute an approved plan in Premiere and export the sequence to create a quality review.</span></div>}

          {selectedAssetId && (
            <section className="transcript-panel analysis-panel audio-panel" id="analysis-step">
              <header className="transcript-header">
                <div>
                  <p className="eyebrow">STEP 2A · AUDIO REVIEW</p>
                  <h2>Transcript &amp; pause analysis</h2>
                  <p className="section-help">
                    Word-level transcripts and local silence intervals help the AI pick clean cuts and soundbites for{" "}
                    <strong>{selectedAsset?.filename}</strong>.
                  </p>
                </div>
                {transcriptConfigLabel(transcriptionConfig)}
                <button
                  type="button"
                  onClick={() =>
                    void (transcript?.status === "failed" && selectedTranscriptionJob
                      ? retry(selectedTranscriptionJob.id)
                      : startTranscription())
                  }
                  disabled={
                    !transcriptionConfig?.configured ||
                    transcript?.status === "processing" ||
                    transcript?.status === "queued"
                  }
                >
                  {transcript?.status === "completed"
                    ? "Re-run transcript"
                    : transcript?.status === "processing" || transcript?.status === "queued"
                      ? "Transcribing…"
                      : transcript?.status === "failed"
                        ? "Retry transcription"
                        : "Create transcript"}
                </button>
                <button type="button" className="secondary export-srt-button" onClick={() => void exportTranscriptSrt()} disabled={transcript?.status !== "completed"} title={transcript?.status === "completed" ? "Download this transcript as UTF-8 SRT" : "Complete a transcript before exporting subtitles"}>Export .srt</button>
              </header>

              <label className="sync-master">Offline speaker diarization
                <select value={diarizationMode} onChange={(event) => setDiarizationMode(event.target.value as "multi_track" | "single_track")}>
                  <option value="multi_track">Separate mic tracks · RMS (no extra ML package)</option>
                  <option value="single_track">Single mixed master · speaker labels (pyannote)</option>
                </select>
              </label>

              {transcriptionConfig?.provider === "faster-whisper" && <label className="sync-master">Local transcript language
                <select value={transcriptionTask} onChange={(event) => setTranscriptionTask(event.target.value as "transcribe" | "translate")}>
                  <option value="transcribe">Keep spoken language (Urdu or English)</option>
                  <option value="translate">Translate speech to English (keep timestamps)</option>
                </select>
              </label>}
              {transcriptionConfig?.provider === "faster-whisper" && transcriptionTask === "translate" && transcriptionConfig.model.toLowerCase().includes("turbo") && <p className="section-help" role="note">The translate task is sent to the local model, but this large-v3-turbo setup returned Urdu during a local check. For English output, set <code>FASTER_WHISPER_MODEL=large-v3</code> and restart the app.</p>}

              {diarizationMode === "single_track" && !transcriptionConfig?.diarization?.configured && <p className="section-help" role="note">{transcriptionConfig?.diarization?.setup_note ?? "Speaker labels need optional pyannote.audio and an HF_TOKEN. Transcription still works; camera switching can use Wide shot."}</p>}

              {!transcriptionConfig?.configured && <details className="quiet-details"><summary>Provider setup details</summary><p>For local transcription, set <code>OPENAI_TRANSCRIPTION_PROVIDER=faster-whisper</code> and install faster-whisper. Single-track diarization also needs optional pyannote.audio and <code>HF_TOKEN</code>.</p></details>}
              {transcriptionConfig?.warning && <details className="quiet-details"><summary>Provider notice</summary><p>{transcriptionConfig.warning}</p></details>}

              {transcript?.error && (
                <p className="error" role="alert">
                  {transcript.error}
                </p>
              )}

              {transcript && (
                <>
                  <div className="scene-summary-strip">
                    <div>
                      <small>Status</small>
                      <strong className={`inline-status ${transcript.status}`}>{transcript.status}</strong>
                    </div>
                    <div>
                      <small>Provider / Model</small>
                      <strong>
                        {transcript.provider} · {transcript.model}
                      </strong>
                    </div>
                    <div>
                      <small>Segments / Words</small>
                      <strong>
                        {transcript.segments.length} / {transcript.words.length}
                      </strong>
                    </div>
                    {transcript.language && (
                      <div>
                        <small>Language</small>
                        <strong>{transcript.language}</strong>
                      </div>
                    )}
                    {transcript.speakers.length > 0 && (
                      <div>
                        <small>Speakers</small>
                        <strong>{transcript.speakers.join(", ")}</strong>
                      </div>
                    )}
                  </div>

                  <input
                    className="transcript-search"
                    type="search"
                    placeholder="Search transcript text…"
                    value={transcriptSearch}
                    onChange={(event) => setTranscriptSearch(event.target.value)}
                  />

                  {transcript.text && transcript.segments.length === 0 && <p className="transcript-text">{transcript.text}</p>}

                  <div className="transcript-segments">
                    {transcript.segments
                      .filter(
                        (segment) =>
                          !transcriptSearch || segment.text.toLocaleLowerCase().includes(transcriptSearch.toLocaleLowerCase())
                      )
                      .map((segment, index) => {
                        const segIndex = transcript.segments.indexOf(segment);
                        const segKey = `${selectedAssetId}:${segIndex}:${segment.start_seconds.toFixed(3)}:${segment.end_seconds.toFixed(3)}`;
                        const action = segmentActions[segKey] ?? "keep";
                        return (
                        <article className={`transcript-segment ${action !== "keep" ? `seg-${action}` : ""}`} key={`${segment.start_seconds}-${index}`}>
                          <time>
                            {timecode(segment.start_seconds)} – {timecode(segment.end_seconds)}
                          </time>
                          <span className="speaker-tag">{segment.speaker_id ?? "Speaker"}</span>
                          <span>{segment.text}</span>
                          <div className="segment-action-group" role="group" aria-label="Reel action for segment">
                            {(["keep", "cut", "mute"] as const).map((mode) => (
                              <button
                                key={mode}
                                type="button"
                                className={`segment-action-btn ${mode} ${action === mode ? "active" : ""}`}
                                onClick={() => setSegmentActions((current) => ({ ...current, [segKey]: mode }))}
                              >
                                {mode === "keep" ? "Keep" : mode === "cut" ? "Cut" : "Mute"}
                              </button>
                            ))}
                          </div>
                          <button
                            type="button"
                            className={`tiny ${pinnedTranscript.some((item) => item.id === `${selectedAssetId}:${segIndex}`) ? "accent-active" : "secondary"}`}
                            onClick={() => togglePinTranscript({
                              id: `${selectedAssetId}:${segIndex}`,
                              assetName: selectedAsset?.filename ?? "Media",
                              startSeconds: segment.start_seconds,
                              endSeconds: segment.end_seconds,
                              speaker: segment.speaker_id,
                              text: segment.text,
                            })}
                          >
                            {pinnedTranscript.some((item) => item.id === `${selectedAssetId}:${segIndex}`) ? "Selected for prompt ✓" : "+ Use in prompt"}
                          </button>
                        </article>
                        );
                      })}
                  </div>

                  {transcript.words.length > 0 && (
                    <details className="word-timestamps">
                      <summary>Word timestamps ({transcript.words.length})</summary>
                      <div>
                        {transcript.words
                          .filter(
                            (word) =>
                              !transcriptSearch || word.text.toLocaleLowerCase().includes(transcriptSearch.toLocaleLowerCase())
                          )
                          .map((word, index) => (
                            <span key={`${word.start_seconds}-${index}`}>
                              <time>{timecode(word.start_seconds)}</time> {word.speaker_id && <b>{word.speaker_id} </b>}
                              {word.text}
                            </span>
                          ))}
                      </div>
                    </details>
                  )}

                  <div className="pause-analysis">
                    <h3>Detected pauses</h3>
                    <p>Silence is measured locally with FFmpeg and is not automatically removed.</p>
                    {transcript.audio_analysis?.silence_intervals?.length ? (
                      <ul>
                        {transcript.audio_analysis.silence_intervals.map((pause, index) => (
                          <li key={`${pause.start_seconds}-${index}`}>
                            <time>
                              {timecode(pause.start_seconds)} – {timecode(pause.end_seconds)}
                            </time>{" "}
                            · {pause.duration_seconds.toFixed(2)}s pause
                            {pause.previous_word_index !== null && pause.next_word_index !== null
                              ? ` · between words ${pause.previous_word_index + 1} and ${pause.next_word_index + 1}`
                              : ""}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p>No pauses above the detection threshold were found.</p>
                    )}
                    {transcript.audio_analysis?.speech_candidates?.length > 0 && (
                      <details>
                        <summary>Non-silent interval candidates ({transcript.audio_analysis.speech_candidates.length})</summary>
                        <ul>
                          {transcript.audio_analysis.speech_candidates.map((interval, index) => (
                            <li key={`${interval.start_seconds}-${index}`}>
                              {timecode(interval.start_seconds)} – {timecode(interval.end_seconds)} ·{" "}
                              {interval.duration_seconds.toFixed(2)}s · {interval.word_indexes.length} timestamped words
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </div>
                </>
              )}
            </section>
          )}

          {selectedAssetId && selectedAsset?.media_kind === "video" && (
            <SceneDescriptions
              selectedAsset={selectedAsset}
              visualConfig={visualConfig}
              visualAnalysis={visualAnalysis}
              visualJob={selectedVisualJob}
              hasKeyframes={Boolean(selectedHasKeyframes)}
              visualFrames={visualFrames}
              visualSearch={visualSearch}
              onVisualSearchChange={setVisualSearch}
              visualSearchResults={visualSearchResults}
              onSelectAsset={selectAsset}
              onStartAnalysis={startVisualAnalysis}
              onRetryJob={retry}
              pinnedSceneIds={pinnedSceneIds}
              onTogglePinScene={togglePinScene}
            />
          )}

          <section className="transcript-panel editing-workspace" id="plan-step">
            <header className="transcript-header">
              <div>
                <p className="eyebrow">STEP 3 · GUIDED PROMPT BUILDER &amp; EDITING PLAN</p>
                <h2>Design Your Edit</h2>
                <p className="section-help">
                  Use the step-by-step builder to pick your video type, pacing, edit options, and pinned scenes — it builds a comprehensive AI prompt you can copy or run directly.
                </p>
              </div>
              <span className={`transcription-config-badge ${editingPlanConfig?.configured ? "configured" : "missing"}`}>
                {canGeneratePlan ? `${editingPlanConfig?.provider} · ${editingPlanConfig?.model}` : "Requires API Credits"}
              </span>
            </header>

            <UsageSummary projectId={projectId} jobs={jobs} assets={assets} />

            <EditingPromptBuilder
              editingPlanConfig={editingPlanConfig}
              assets={assets}
              selectedAsset={selectedAsset}
              audioOnlySelected={selectedAudioOnly}
              selectedMediaOnly={selectedMediaOnly}
              onSelectedMediaOnlyChange={setSelectedMediaOnly}
              onTightenPausesChange={setTightenDetectedPauses}
              editingInstruction={editingInstruction}
              onEditingInstructionChange={setEditingInstruction}
              onGeneratePlan={() => void generateEditingPlan()}
              generationBusy={planGenerationBusy}
              generationFeedback={planGenerationFeedback}
              hasGenerationContext={hasGenerationContext}
              pinnedScenes={pinnedScenes}
              pinnedTranscript={pinnedTranscript}
              onRemovePinnedScene={(id) => setPinnedScenes((current) => current.filter((item) => item.id !== id))}
              onClearPinnedScenes={() => setPinnedScenes([])}
              onRemovePinnedTranscript={(id) => setPinnedTranscript((current) => current.filter((item) => item.id !== id))}
              onClearPinnedTranscript={() => setPinnedTranscript([])}
            />

            <PlanReviewPanel
              editingRequests={editingRequests}
              selectedEditingRequestId={selectedEditingRequestId}
              onSelectEditingRequest={(id) => {
                setSelectedEditingRequestId(id);
                setViewRevisionId("");
                setCompareRevisionId("");
              }}
              selectedEditingRequest={selectedEditingRequest}
              onEditPrompt={() => { setActiveStep(3); setStep3Tab("prompt"); }}
              onNavigateToStep3={() => { setActiveStep(3); setStep3Tab("prompt"); }}
              onNavigateToStep4={() => setActiveStep(4)}
              selectedPlanRevision={selectedPlanRevision}
              latestPlanRevision={latestPlanRevision}
              viewRevisionId={viewRevisionId}
              onViewRevision={(id) => setViewRevisionId(id)}
              compareRevisionId={compareRevisionId}
              onCompareRevision={(id) => setCompareRevisionId(id)}
              compareRevision={compareRevision}
              assets={assets}
              projectId={projectId}
              assetThumbnails={thumbs}
              segmentActions={segmentActions}
              onSegmentActionChange={(key, action) => setSegmentActions((current) => ({ ...current, [key]: action }))}
              onBulkSegmentActions={(updates) => setSegmentActions((current) => ({ ...current, ...updates }))}
              engine={engine}
              premiereProjectLink={premiereProjectLink}
              executionJobs={executionJobs}
              qualityReports={qualityReports}
              qualityRevisionText={qualityRevisionText}
              onQualityRevisionTextChange={(reportId, value) =>
                setQualityRevisionText((current) => ({ ...current, [reportId]: value }))
              }
              qualityIssueSelection={qualityIssueSelection}
              onToggleQualityIssue={(reportId, key, checked) =>
                setQualityIssueSelection((current) => ({
                  ...current,
                  [reportId]: checked
                    ? [...(current[reportId] ?? []), key]
                    : (current[reportId] ?? []).filter((item) => item !== key),
                }))
              }
              revisionInstruction={revisionInstruction}
              onRevisionInstructionChange={setRevisionInstruction}
              onReviseEditingPlan={() => void reviseEditingPlan()}
              editingPlanConfig={editingPlanConfig}
              onApprovePlan={(revisionId) => void approvePlan(revisionId)}
              onLinkPremiereProject={() => void linkPremiereProject()}
              onExecutePlan={(revisionId, introAssetId, outroAssetId) => void executePlan(revisionId, introAssetId, outroAssetId)}
              onAutoRender={autoRenderPlan}
              onManualRender={manualRenderReel}
              executionError={step4Error}
              executionBusy={executionBusy}
              executionCooldownSeconds={executionCooldownSeconds}
              executionSummary={executionSummary}
              onClearExecutionHistory={() => void clearExecutionHistory()}
              clearingHistory={clearingExecutionHistory}
              historyFeedback={executionHistoryFeedback}
              syncResult={projectSync}
              targetSequenceId={targetSequenceId}
              onTargetSequenceChange={setTargetSequenceId}
              forceRePlace={forceRePlace}
              onForceRePlaceChange={setForceRePlace}
              onCancelExecution={(jobId) => void cancelExecution(jobId)}
              onReviewExport={(reportId) => void reviewExport(reportId)}
              onApproveQuality={(reportId) => void approveQuality(reportId)}
              onDeliverQuality={(reportId) => void deliverQuality(reportId)}
              onRequestQualityRevision={(report) => void requestQualityRevision(report)}
            />
          </section>
        </section>

        <p className="note">
          Scene detection, pause detection, and frame extraction run locally with FFmpeg. Transcription sends extracted audio and visual analysis sends selected keyframes only to the configured provider. Original media files stay untouched in their source locations.
        </p>
        <footer className="studio-actionbar">
          <div className="preflight-mini" aria-label="Pre-flight status">
            {[["CEP", engine.connected], ["Project", Boolean(engine.project_guid && premiereProjectLink?.premiere_project_guid === engine.project_guid)], ["Sequence", Boolean(engine.active_sequence_id)], ["Authorized", Boolean(engine.authorized_media_paths?.length)], ["Sync", Boolean(projectSync)]].map(([label, ready]) => <span key={String(label)} className={`mini-status ${ready ? "ready" : "pending"}`}><i />{label as string}</span>)}
          </div>
          <button type="button" className="secondary" onClick={() => setActiveStep((step) => Math.max(1, step - 1) as 1 | 2 | 3 | 4 | 5)} disabled={activeStep === 1}>Previous</button>
          <button type="button" className="studio-primary" onClick={goToNextStep} disabled={activeStep === 5 || nextBuffered}>
            {nextBuffered ? "Next…" : "Next"}
          </button>
          <span className="studio-inline-status" role="status">{stepSuccess ? "Step Completed" : activeStep === 1 ? `${assets.length} media items in project` : activeStep === 2 ? (projectSync ? "Sync analysis ready" : "Choose a master and analyze sync") : activeStep === 3 ? (selectedAsset ? `Reviewing ${selectedAsset.filename}` : "Select a source in Media to inspect transcript or scenes") : activeStep === 4 ? (selectedPlanRevision ? `Plan ${selectedPlanRevision.status}` : "Approve a plan to send it to Premiere") : `${qualityReports.length} export reviews`}</span>
        </footer>
      </section>
    </main>
  );
}

function transcriptConfigLabel(config: TranscriptionConfig | null) {
  return (
    <span className={`transcription-config-badge ${config?.configured ? "configured" : "missing"}`}>
      {config?.configured ? `${config.provider} · ${config.model}` : "Provider Not Configured"}
    </span>
  );
}
