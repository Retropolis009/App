import { useEffect, useMemo, useState } from "react";
import type { Asset, EditingPlanConfig, PinnedSceneNote, PinnedTranscriptNote } from "../types";
import { timecode } from "../types";
import { ErrorNotice } from "./ErrorNotice";

type VideoType = { id: string; label: string; description: string; defaults: { duration: number; aspect: string; pacing: string; style: string } };
type EditToggle = { id: string; label: string; description: string; support: "cep" | "planned" };

const VIDEO_TYPES: VideoType[] = [
  {
    id: "youtube",
    label: "YouTube Video",
    description: "Structured story with hook, clear chapters, and strong pacing.",
    defaults: { duration: 180, aspect: "16:9", pacing: "balanced", style: "clean" },
  },
  {
    id: "short",
    label: "Short / Reel / TikTok",
    description: "Fast vertical highlight crafted to grab attention in the first 3 seconds.",
    defaults: { duration: 60, aspect: "9:16", pacing: "fast", style: "energetic" },
  },
  {
    id: "product_demo",
    label: "Product Demo",
    description: "Feature walkthrough pairing spoken benefits with clean demo shots.",
    defaults: { duration: 90, aspect: "16:9", pacing: "balanced", style: "corporate" },
  },
  {
    id: "interview",
    label: "Interview / Podcast",
    description: "Best soundbites trimmed tight, removing tangents and dead air.",
    defaults: { duration: 180, aspect: "16:9", pacing: "calm", style: "conversational" },
  },
  {
    id: "tutorial",
    label: "Tutorial / How-To",
    description: "Step-by-step instructional flow with clear visual callouts.",
    defaults: { duration: 240, aspect: "16:9", pacing: "balanced", style: "clean" },
  },
  {
    id: "highlight",
    label: "Event / Highlight Recap",
    description: "Best visual moments cut tightly into an energetic recap reel.",
    defaults: { duration: 90, aspect: "16:9", pacing: "dynamic", style: "cinematic" },
  },
  {
    id: "promo",
    label: "Promo / Ad Spot",
    description: "Crisp problem-solution-CTA sequence built to convert.",
    defaults: { duration: 30, aspect: "16:9", pacing: "fast", style: "corporate" },
  },
  {
    id: "documentary",
    label: "Mini-Documentary",
    description: "Narrative arc with breathing room, storytelling, and rich B-roll.",
    defaults: { duration: 300, aspect: "16:9", pacing: "calm", style: "documentary" },
  },
];

const ASPECT_RATIOS = [
  { id: "16:9", label: "16:9 Landscape", hint: "YouTube · Desktop (1920×1080)" },
  { id: "9:16", label: "9:16 Vertical", hint: "Reels · Shorts · TikTok (1080×1920)" },
  { id: "1:1", label: "1:1 Square", hint: "Social Feeds (1080×1080)" },
  { id: "4:3", label: "4:3 Classic", hint: "Presentations · Retro" },
];

const DURATION_PRESETS = [
  { seconds: 30, label: "30s" },
  { seconds: 60, label: "1 min" },
  { seconds: 90, label: "90s" },
  { seconds: 120, label: "2 min" },
  { seconds: 180, label: "3 min" },
  { seconds: 300, label: "5 min" },
  { seconds: 600, label: "10 min" },
];

const PACING_OPTIONS = [
  { id: "fast", label: "Fast & Punchy", desc: "Quick cuts every 2–4 seconds, high retention." },
  { id: "balanced", label: "Balanced", desc: "Natural rhythm with room for key points." },
  { id: "calm", label: "Calm & Thoughtful", desc: "Longer shots and breathing room." },
  { id: "dynamic", label: "Dynamic / Varied", desc: "Fast hooks, slower emotional beats." },
];

const STYLE_OPTIONS = [
  { id: "clean", label: "Clean & Minimal" },
  { id: "cinematic", label: "Cinematic" },
  { id: "documentary", label: "Documentary" },
  { id: "energetic", label: "Energetic" },
  { id: "corporate", label: "Corporate / Polished" },
  { id: "conversational", label: "Conversational" },
];

const TRANSITION_OPTIONS = [
  { id: "cut", label: "Hard cuts only (CEP ready)" },
  { id: "cross_dissolve", label: "Subtle cross dissolves (planned)" },
  { id: "dip_to_black", label: "Dip to black between sections (planned)" },
  { id: "wipe", label: "Clean wipes (planned)" },
];

const EDIT_TOGGLES: EditToggle[] = [
  { id: "select_best", label: "Select & trim best clips", description: "Keep strongest spoken & visual segments only.", support: "cep" },
  { id: "reorder", label: "Reorder for stronger hook", description: "Open with the most engaging moment first.", support: "cep" },
  { id: "remove_silence", label: "Tighten long pauses", description: "Use local FFmpeg silence detection with safe speech padding in the offline rough cut.", support: "cep" },
  { id: "b_roll", label: "Layer B-roll cutaways", description: "Cover edits with matching silent/visual shots.", support: "planned" },
  { id: "captions", label: "Add subtitles / captions", description: "Burned-in or styled captions for spoken audio.", support: "planned" },
  { id: "titles", label: "Title overlays / lower thirds", description: "Key takeaways, names, and section headers.", support: "planned" },
  { id: "audio_polish", label: "Audio polish & leveling", description: "Balance dialogue levels and reduce distraction.", support: "planned" },
  { id: "intro_outro", label: "Intro hook & outro CTA", description: "Clear opening setup and closing call to action.", support: "planned" },
];

const MUSIC_OPTIONS = [
  "No background music",
  "Subtle upbeat corporate bed",
  "Warm acoustic / lo-fi background",
  "Cinematic building underscore",
  "Energetic modern electronic",
];

type EditingPromptBuilderProps = {
  editingPlanConfig: EditingPlanConfig | null;
  assets: Asset[];
  selectedAsset: Asset | undefined;
  audioOnlySelected: boolean;
  selectedMediaOnly: boolean;
  onSelectedMediaOnlyChange: (value: boolean) => void;
  onTightenPausesChange: (value: boolean) => void;
  editingInstruction: string;
  onEditingInstructionChange: (value: string) => void;
  onGeneratePlan: () => void;
  generationBusy?: boolean;
  generationFeedback?: string;
  hasGenerationContext?: boolean;
  pinnedScenes: PinnedSceneNote[];
  pinnedTranscript: PinnedTranscriptNote[];
  onRemovePinnedScene: (id: string) => void;
  onClearPinnedScenes: () => void;
  onRemovePinnedTranscript: (id: string) => void;
  onClearPinnedTranscript: () => void;
};

export function EditingPromptBuilder({
  editingPlanConfig,
  assets,
  selectedAsset,
  audioOnlySelected,
  selectedMediaOnly,
  onSelectedMediaOnlyChange,
  onTightenPausesChange,
  editingInstruction,
  onEditingInstructionChange,
  onGeneratePlan,
  generationBusy = false,
  generationFeedback = "",
  hasGenerationContext = false,
  pinnedScenes,
  pinnedTranscript,
  onRemovePinnedScene,
  onClearPinnedScenes,
  onRemovePinnedTranscript,
  onClearPinnedTranscript,
}: EditingPromptBuilderProps) {
  const [builderStep, setBuilderStep] = useState<number>(1);
  const [mode, setMode] = useState<"guided" | "manual">("guided");
  const [workspaceTab, setWorkspaceTab] = useState<"prompt" | "generate">("prompt");
  const [videoType, setVideoType] = useState<string>("youtube");
  const [goal, setGoal] = useState<string>("");
  const [audience, setAudience] = useState<string>("");
  const [durationSeconds, setDurationSeconds] = useState<number>(90);
  const [durationDraft, setDurationDraft] = useState<{ minutes: string; seconds: string }>({ minutes: "1", seconds: "30" });
  const [aspectRatio, setAspectRatio] = useState<string>("16:9");
  const [pacing, setPacing] = useState<string>("balanced");
  const [style, setStyle] = useState<string>("clean");
  const [transition, setTransition] = useState<string>("cut");
  const [selectedOps, setSelectedOps] = useState<string[]>(["select_best", "reorder"]);
  const [music, setMusic] = useState<string>("No background music");
  const [mustInclude, setMustInclude] = useState<string>("");
  const [excludeNotes, setExcludeNotes] = useState<string>("");
  const [branding, setBranding] = useState<string>("");
  const [copied, setCopied] = useState(false);

  const activeType = VIDEO_TYPES.find((item) => item.id === videoType) ?? VIDEO_TYPES[0];
  const activePacing = PACING_OPTIONS.find((item) => item.id === pacing) ?? PACING_OPTIONS[1];
  const activeStyle = STYLE_OPTIONS.find((item) => item.id === style) ?? STYLE_OPTIONS[0];
  const activeTransition = TRANSITION_OPTIONS.find((item) => item.id === transition) ?? TRANSITION_OPTIONS[0];
  const selectedMediaLabel = "Use selected file only";

  const assembledPrompt = useMemo(() => {
    const lines: string[] = [];
    lines.push(
      `Create a ${durationSeconds}-second ${activeType.label.toLowerCase()} in ${aspectRatio} aspect ratio with a ${activeStyle.label.toLowerCase()} style and ${activePacing.label.toLowerCase()} pacing.`
    );
    if (goal.trim()) lines.push(`Primary goal: ${goal.trim()}.`);
    if (audience.trim()) lines.push(`Target audience: ${audience.trim()}.`);

    const chosenEdits = EDIT_TOGGLES.filter((op) => selectedOps.includes(op.id)).map((op) => op.label.toLowerCase());
    if (chosenEdits.length > 0) {
      lines.push(`Editing operations to apply: ${chosenEdits.join(", ")}.`);
    }
    lines.push(`Transitions: ${activeTransition.label.replace(/\s*\([^)]*\)/g, "").toLowerCase()}.`);
    if (music !== "No background music") {
      lines.push(`Music direction: ${music.toLowerCase()}.`);
    } else {
      lines.push("Music: keep original dialogue/audio clean with no background music.");
    }
    if (mustInclude.trim()) lines.push(`Must include: ${mustInclude.trim()}.`);
    if (excludeNotes.trim()) lines.push(`Exclude / avoid: ${excludeNotes.trim()}.`);
    if (branding.trim()) lines.push(`Branding notes: ${branding.trim()}.`);
    if (pinnedScenes.length > 0) {
      lines.push("Prioritize these pinned scenes:");
      for (const scene of pinnedScenes) {
        lines.push(
          `- ${scene.assetName} [${timecode(scene.startSeconds)}–${timecode(scene.endSeconds)}]: ${scene.description}`
        );
      }
    }
    if (pinnedTranscript.length > 0) {
      lines.push("Prioritize these selected transcript excerpts:");
      for (const item of pinnedTranscript) {
        lines.push(`- ${item.assetName} [${timecode(item.startSeconds)}–${timecode(item.endSeconds)}]${item.speaker ? ` ${item.speaker}:` : ":"} ${item.text}`);
      }
    }
    lines.push(
      `Target export: ${aspectRatio === "9:16" ? "1080×1920" : aspectRatio === "1:1" ? "1080×1080" : aspectRatio === "4:3" ? "1440×1080" : "1920×1080"} MP4 (H.264 / AAC). Keep timeline contiguous and strictly grounded in the analyzed footage.`
    );
    return lines.join("\n");
  }, [
    durationSeconds,
    activeType,
    aspectRatio,
    activeStyle,
    activePacing,
    goal,
    audience,
    selectedOps,
    activeTransition,
    music,
    mustInclude,
    excludeNotes,
    branding,
    pinnedScenes,
    pinnedTranscript,
  ]);

  useEffect(() => {
    if (mode === "guided") {
      onEditingInstructionChange(assembledPrompt);
    }
  }, [assembledPrompt, mode, onEditingInstructionChange]);

  const selectVideoType = (type: VideoType) => {
    setVideoType(type.id);
    setDurationSeconds(type.defaults.duration);
    setAspectRatio(type.defaults.aspect);
    setPacing(type.defaults.pacing);
    setStyle(type.defaults.style);
    setDurationDraft({ minutes: String(Math.floor(type.defaults.duration / 60)), seconds: String(type.defaults.duration % 60).padStart(2, "0") });
  };

  const setDuration = (total: number) => {
    const safe = Math.max(1, Math.min(3600, Math.round(total)));
    setDurationSeconds(safe);
    setDurationDraft({ minutes: String(Math.floor(safe / 60)), seconds: String(safe % 60).padStart(2, "0") });
  };

  const editDurationPart = (part: "minutes" | "seconds", value: string) => {
    if (!/^\d{0,3}$/.test(value)) return;
    const next = { ...durationDraft, [part]: value };
    setDurationDraft(next);
    const minutes = Number(next.minutes || 0);
    const seconds = Number(next.seconds || 0);
    setDurationSeconds(Math.max(1, Math.min(3600, minutes * 60 + seconds)));
  };

  const commitDurationDraft = () => setDuration(Number(durationDraft.minutes || 0) * 60 + Number(durationDraft.seconds || 0));

  const adjustDuration = (delta: number) => setDuration(durationSeconds + delta);

  const applyWorkflowPreset = (preset: "podcast" | "reel" | "pauses" | "hook") => {
    setWorkspaceTab("prompt");
    setMode("guided");
    if (preset === "podcast") {
      selectVideoType(VIDEO_TYPES.find((item) => item.id === "interview") ?? VIDEO_TYPES[0]);
      setSelectedOps(["select_best", "reorder", "remove_silence"]);
      onTightenPausesChange(true);
      setGoal("Create a clear, engaging multi-camera podcast edit with strong speaker coverage.");
    } else if (preset === "reel") {
      selectVideoType(VIDEO_TYPES.find((item) => item.id === "short") ?? VIDEO_TYPES[0]);
      setDuration(30);
      setPacing("fast");
      setSelectedOps(["select_best", "reorder"]);
      setGoal("Make a vertical reel that opens with the strongest moment.");
    } else if (preset === "pauses") {
      setSelectedOps((current) => current.includes("remove_silence") ? current : [...current, "remove_silence"]);
      onTightenPausesChange(true);
      setGoal("Tighten long pauses while preserving natural breathing room and complete thoughts.");
      setBuilderStep(3);
    } else {
      setSelectedOps(["select_best"]);
      setGoal("Use only the strongest hook and most compelling opening soundbite.");
    }
  };

  const toggleOp = (id: string) => {
    const selected = !selectedOps.includes(id);
    setSelectedOps((current) => {
      return selected ? [...current, id] : current.filter((item) => item !== id);
    });
    if (id === "remove_silence") onTightenPausesChange(selected);
  };

  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(editingInstruction || assembledPrompt);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      /* clipboard permission unavailable */
    }
  };

  const resetBuilder = () => {
    setVideoType("youtube");
    setGoal("");
    setAudience("");
    setDurationSeconds(90);
    setDurationDraft({ minutes: "1", seconds: "30" });
    setAspectRatio("16:9");
    setPacing("balanced");
    setStyle("clean");
    setTransition("cut");
    setSelectedOps(["select_best", "reorder"]);
    onTightenPausesChange(false);
    setMusic("No background music");
    setMustInclude("");
    setExcludeNotes("");
    setBranding("");
    setBuilderStep(1);
    setMode("guided");
    onClearPinnedScenes();
  };

  const plannedOpsSelected = EDIT_TOGGLES.filter((op) => selectedOps.includes(op.id) && op.support === "planned");

  const steps = [
    { num: 1, title: "Video type & goal" },
    { num: 2, title: "Format & pacing" },
    { num: 3, title: "Edit options" },
    { num: 4, title: "Focus & scenes" },
    { num: 5, title: "Review prompt" },
  ];

  return (
    <div className="prompt-builder">
      <div className="workflow-preset-row" aria-label="Prompt presets">
        <span>Start with a preset</span>
        <button type="button" className="workflow-preset" onClick={() => applyWorkflowPreset("podcast")}>Podcast Multi-Cam</button>
        <button type="button" className="workflow-preset" onClick={() => applyWorkflowPreset("reel")}>30s Vertical Reel</button>
        <button type="button" className="workflow-preset" onClick={() => applyWorkflowPreset("pauses")}>Tighten Pauses</button>
        <button type="button" className="workflow-preset" onClick={() => applyWorkflowPreset("hook")}>Best Hook Only</button>
      </div>
      <div className="prompt-workspace-tabs" role="tablist" aria-label="Editing workflow">
        <button type="button" role="tab" aria-selected={workspaceTab === "prompt"} className={workspaceTab === "prompt" ? "active" : ""} onClick={() => setWorkspaceTab("prompt")}>
          <span className="workspace-tab-number">01</span><span><strong>Prompt Builder</strong><small>Create And Review Your Prompt</small></span>
        </button>
        <button type="button" role="tab" aria-selected={workspaceTab === "generate"} className={workspaceTab === "generate" ? "active generate-tab" : "generate-tab"} onClick={() => setWorkspaceTab("generate")}>
          <span className="workspace-tab-number">02</span><span><strong>Generate Plan</strong><small>Send It To The AI Editor</small></span>
        </button>
      </div>

      {workspaceTab === "prompt" && <>
      <div className="builder-mode-bar">
        <div className="mode-switch" role="tablist" aria-label="Prompt authoring mode">
          <button
            type="button"
            role="tab" aria-selected={mode === "guided"}
            className={`chip mode-chip guided-mode ${mode === "guided" ? "active" : ""}`}
            onClick={() => setMode("guided")}
          >
            Guided Builder
          </button>
          <button
            type="button"
            role="tab" aria-selected={mode === "manual"}
            className={`chip mode-chip manual-mode ${mode === "manual" ? "active" : ""}`}
            onClick={() => setMode("manual")}
          >
            Freeform Editor
          </button>
        </div>
        <button type="button" className="tiny secondary" onClick={resetBuilder}>
          Reset Options
        </button>
      </div>

      {mode === "guided" && (
        <>
          <div className="builder-steps" role="tablist" aria-label="Prompt builder steps">
            {steps.map((step) => (
              <button
                key={step.num}
                type="button"
                className={`builder-step-pill ${builderStep === step.num ? "active" : builderStep > step.num ? "done" : ""}`}
                onClick={() => setBuilderStep(step.num)}
              >
                <span>{builderStep > step.num ? "✓" : step.num}</span>
                {step.title}
              </button>
            ))}
          </div>

          <div className="builder-card">
            {builderStep === 1 && (
              <div className="builder-pane">
                <h3>1. What kind of video are you making?</h3>
                <p className="section-help">Pick a starting preset — this automatically suggests sensible duration, aspect ratio, pacing, and style.</p>
                <div className="option-grid cols-4">
                  {VIDEO_TYPES.map((type) => (
                    <button
                      type="button"
                      key={type.id}
                      className={`option-card ${videoType === type.id ? "selected" : ""}`}
                      onClick={() => selectVideoType(type)}
                    >
                      <strong>{type.label}</strong>
                      <span>{type.description}</span>
                    </button>
                  ))}
                </div>
                <div className="field-row">
                  <label className="editing-label">
                    What should this video achieve? (optional)
                    <input
                      type="text"
                      value={goal}
                      onChange={(event) => setGoal(event.target.value)}
                      placeholder="e.g., Explain our new pricing and convince viewers to book a demo"
                    />
                  </label>
                  <label className="editing-label">
                    Target audience (optional)
                    <input
                      type="text"
                      value={audience}
                      onChange={(event) => setAudience(event.target.value)}
                      placeholder="e.g., Small business owners, beginners, tech reviewers"
                    />
                  </label>
                </div>
              </div>
            )}

            {builderStep === 2 && (
              <div className="builder-pane">
                <h3>2. Format, length, pacing, and visual style</h3>
                <div className="sub-section">
                  <span className="sub-label">Target duration · {Math.floor(durationSeconds / 60)}m {durationSeconds % 60}s</span>
                  <div className="filter-chips">
                    {DURATION_PRESETS.map((preset) => (
                      <button
                        type="button"
                        key={preset.seconds}
                        className={`chip ${durationSeconds === preset.seconds ? "active" : ""}`}
                        onClick={() => setDuration(preset.seconds)}
                      >
                        {preset.label}
                      </button>
                    ))}
                    <div className="duration-entry">
                      <span>Custom duration</span>
                      <span className="duration-fields">
                      <button type="button" className="duration-stepper" aria-label="Subtract one minute" onClick={() => adjustDuration(-60)}>−1m</button>
                      <input
                        type="text"
                        inputMode="numeric"
                        pattern="[0-9]*"
                        maxLength={3}
                        aria-label="Duration minutes"
                        value={durationDraft.minutes}
                        onChange={(event) => editDurationPart("minutes", event.target.value)}
                        onBlur={commitDurationDraft}
                      />
                      <span>min</span>
                      <button type="button" className="duration-stepper" aria-label="Subtract one second" onClick={() => adjustDuration(-1)}>−</button>
                      <input
                        type="text"
                        inputMode="numeric"
                        pattern="[0-9]*"
                        maxLength={3}
                        aria-label="Duration seconds"
                        value={durationDraft.seconds}
                        onChange={(event) => editDurationPart("seconds", event.target.value)}
                        onBlur={commitDurationDraft}
                      />
                      <span>sec</span>
                      <button type="button" className="duration-stepper" aria-label="Add one second" onClick={() => adjustDuration(1)}>+</button>
                      <button type="button" className="duration-stepper" aria-label="Add one minute" onClick={() => adjustDuration(60)}>+1m</button>
                      </span>
                    </div>
                  </div>
                </div>

                <div className="sub-section">
                  <span className="sub-label">Aspect ratio</span>
                  <div className="option-grid cols-4">
                    {ASPECT_RATIOS.map((ratio) => (
                      <button
                        type="button"
                        key={ratio.id}
                        className={`option-card ${aspectRatio === ratio.id ? "selected" : ""}`}
                        onClick={() => setAspectRatio(ratio.id)}
                      >
                        <strong>{ratio.label}</strong>
                        <span>{ratio.hint}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="sub-section">
                  <span className="sub-label">Pacing</span>
                  <div className="option-grid cols-4">
                    {PACING_OPTIONS.map((item) => (
                      <button
                        type="button"
                        key={item.id}
                        className={`option-card ${pacing === item.id ? "selected" : ""}`}
                        onClick={() => setPacing(item.id)}
                      >
                        <strong>{item.label}</strong>
                        <span>{item.desc}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="sub-section">
                  <span className="sub-label">Editing style</span>
                  <div className="filter-chips">
                    {STYLE_OPTIONS.map((item) => (
                      <button
                        type="button"
                        key={item.id}
                        className={`chip ${style === item.id ? "active" : ""}`}
                        onClick={() => setStyle(item.id)}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {builderStep === 3 && (
              <div className="builder-pane">
                <h3>3. Choose the types of edits you want</h3>
                <p className="section-help">
                  Badges show what your current Premiere Pro 2023 CEP bridge can run automatically today versus what will be included in the plan for manual finish or future handlers.
                </p>
                <div className="option-grid cols-2">
                  {EDIT_TOGGLES.map((op) => {
                    const active = selectedOps.includes(op.id);
                    return (
                      <button
                        type="button"
                        key={op.id}
                        className={`option-card toggle-card ${active ? "selected" : ""}`}
                        aria-pressed={active}
                        onClick={() => toggleOp(op.id)}
                      >
                        <div className="toggle-card-head">
                          <strong>
                            <span className="check-indicator">{active ? "✓" : ""}</span>
                            {op.label}
                          </strong>
                          <span className={`support-pill ${op.support}`}>
                            {op.support === "cep" ? "CEP ready" : "Planned"}
                          </span>
                        </div>
                        <span>{op.description}</span>
                      </button>
                    );
                  })}
                </div>

                {plannedOpsSelected.length > 0 && (
                  <p className="callout info">
                    <strong>Heads up:</strong> You selected {plannedOpsSelected.map((o) => o.label.toLowerCase()).join(", ")}. The AI will include them in the plan, and Premiere auto-execution will pause those specific steps until their CEP handlers are added.
                  </p>
                )}

                <div className="field-row">
                  <label className="editing-label">
                    Transition style
                    <select value={transition} onChange={(event) => setTransition(event.target.value)}>
                      {TRANSITION_OPTIONS.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="editing-label">
                    Music direction
                    <select value={music} onChange={(event) => setMusic(event.target.value)}>
                      {MUSIC_OPTIONS.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>
            )}

            {builderStep === 4 && (
              <div className="builder-pane">
                <h3>4. Content focus, exclusions, and pinned scenes</h3>
                <div className="field-row">
                  <label className="editing-label">
                    Must-include topics or moments
                    <textarea
                      className="editing-instructions compact-textarea"
                      value={mustInclude}
                      onChange={(event) => setMustInclude(event.target.value)}
                      placeholder="e.g., Customer quote about time savings, live product demo, pricing overview"
                    />
                  </label>
                  <label className="editing-label">
                    What to exclude / cut out
                    <textarea
                      className="editing-instructions compact-textarea"
                      value={excludeNotes}
                      onChange={(event) => setExcludeNotes(event.target.value)}
                      placeholder="e.g., Setup chatter, off-topic jokes, repeated takes, shaky camera shots"
                    />
                  </label>
                </div>
                <label className="editing-label">
                  Branding / visual notes (optional)
                  <input
                    type="text"
                    value={branding}
                    onChange={(event) => setBranding(event.target.value)}
                    placeholder="e.g., Clean white captions, company logo in top-right, dark blue title cards"
                  />
                </label>

                <div className="sub-section">
                  <span className="sub-label">Selected transcript excerpts ({pinnedTranscript.length})</span>
                  {pinnedTranscript.length > 0 && <div className="pinned-list">
                    {pinnedTranscript.map((item) => <div className="pinned-chip" key={item.id}>
                      <span><strong>{item.assetName}</strong> · {timecode(item.startSeconds)}–{timecode(item.endSeconds)} — {item.text}</span>
                      <button type="button" className="tiny secondary" onClick={() => onRemovePinnedTranscript(item.id)}>Remove</button>
                    </div>)}
                    <button type="button" className="tiny secondary" onClick={onClearPinnedTranscript}>Clear transcript selections</button>
                  </div>}
                  {pinnedTranscript.length === 0 && <p className="section-help">Select a transcript line in Step 2A to prioritize a specific soundbite.</p>}
                </div>
                <div className="sub-section">
                  <span className="sub-label">Pinned scenes from Scene Descriptions ({pinnedScenes.length})</span>
                  {pinnedScenes.length === 0 ? (
                    <p className="section-help">
                      Tip: Go up to <strong>Step 2B · Scene descriptions</strong> and click <strong>+ Use in prompt</strong> on any shot you want the AI to prioritize.
                    </p>
                  ) : (
                    <div className="pinned-list">
                      {pinnedScenes.map((scene) => (
                        <div className="pinned-chip" key={scene.id}>
                          <span>
                            <strong>{scene.assetName}</strong> · {timecode(scene.startSeconds)}–{timecode(scene.endSeconds)} — {scene.description}
                          </span>
                          <button type="button" className="tiny secondary" onClick={() => onRemovePinnedScene(scene.id)}>
                            Remove
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {builderStep === 5 && (
              <div className="builder-pane">
                <h3>5. Generated AI prompt — review, copy, or generate</h3>
                <p className="section-help">
                  This prompt was built from your selections. Copy it to use anywhere, switch to Freeform editor to tweak it manually, or click <strong>Generate editing plan</strong>.
                </p>
                <div className="prompt-summary-tags">
                  <span>{activeType.label}</span>
                  <span>{durationSeconds}s</span>
                  <span>{aspectRatio}</span>
                  <span>{activePacing.label}</span>
                  <span>{activeStyle.label}</span>
                  <span>{selectedOps.length} edit option{selectedOps.length === 1 ? "" : "s"}</span>
                </div>
              </div>
            )}

            <div className="builder-nav">
              <button
                type="button"
                className="secondary"
                disabled={builderStep === 1}
                onClick={() => setBuilderStep((step) => Math.max(1, step - 1))}
              >
                ← Back
              </button>
              <span className="step-indicator">Step {builderStep} of {steps.length}</span>
              {builderStep < steps.length ? (
                <button type="button" onClick={() => setBuilderStep((step) => Math.min(steps.length, step + 1))}>
                  Next →
                </button>
              ) : (
                <button type="button" className="secondary" onClick={() => void copyPrompt()}>
                  {copied ? "Copied prompt ✓" : "Copy prompt"}
                </button>
              )}
            </div>
          </div>
        </>
      )}

      <div className="final-prompt-box">
        <div className="final-prompt-head">
          <div className="prompt-workspace-heading">
            <p className="eyebrow">PROMPT WORKSPACE · STEP 3 OUTPUT</p>
            <label className="editing-label" htmlFor="editing-instructions">
              {mode === "guided" ? "Your generated editing prompt" : "Your custom editing prompt"}
            </label>
            <p className="section-help">Your prompt appears here as you build it. Review or edit it before continuing to Generate Plan.</p>
          </div>
          <button type="button" className="tiny secondary" onClick={() => void copyPrompt()}>
            {copied ? "Copied ✓" : "Copy prompt"}
          </button>
        </div>
        <textarea
          id="editing-instructions"
          className="editing-instructions prompt-preview"
          value={editingInstruction}
          onChange={(event) => {
            if (mode === "guided") setMode("manual");
            onEditingInstructionChange(event.target.value);
          }}
          placeholder="For example: Make a concise 90-second product story for small business owners. Open with a strong customer statement, keep the product demo, and avoid the setup discussion."
          maxLength={12000}
        />
        <div className="editing-controls">
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={selectedMediaOnly}
              onChange={(event) => onSelectedMediaOnlyChange(event.target.checked)}
              disabled={!selectedAsset || audioOnlySelected}
            />
            {selectedMediaLabel}{selectedAsset ? ` (${selectedAsset.filename})` : ""}
          </label>
          {audioOnlySelected && <small className="selected-file-hint">Audio-only file selected — your project videos will be included automatically.</small>}
          <button
            type="button"
            className="generate-plan-button"
            onClick={() => setWorkspaceTab("generate")}
          >
            Continue To Generate Plan <span aria-hidden="true">→</span>
          </button>
          {!editingPlanConfig?.configured && <small className="offline-plan-note">AI prompt-to-plan needs API credits. Local sync, offline rough cut, and pause tightening work offline.</small>}
          {generationFeedback && (generationFeedback.startsWith("Plan generated") || generationFeedback.startsWith("Plan request queued") ? <p className="callout success action-outcome" role="status">{generationFeedback}</p> : <ErrorNotice message={generationFeedback} compact />)}
        </div>
      </div>
      </>}

      {workspaceTab === "generate" && <section className="plan-generation-tab">
        <div className="plan-generation-heading"><span className="generation-icon" aria-hidden="true">✦</span><div><p className="eyebrow">STEP 2 · AI PLAN GENERATION</p><h3>Turn Your Prompt Into An Editing Plan</h3><p className="section-help">Review your prompt, choose the source footage, then generate a structured plan for review.</p></div></div>
        <div className="generation-prompt-preview"><span className="sub-label">Prompt Being Sent</span><p>{editingInstruction || "Your prompt is empty. Return to Prompt Builder to create one."}</p><button type="button" className="tiny secondary" onClick={() => setWorkspaceTab("prompt")}>Edit Prompt</button></div>
        <label className="checkbox-label generation-source"><input type="checkbox" checked={selectedMediaOnly} onChange={(event) => onSelectedMediaOnlyChange(event.target.checked)} disabled={!selectedAsset || audioOnlySelected} />{selectedMediaLabel}{selectedAsset ? ` (${selectedAsset.filename})` : ""}</label>
        {audioOnlySelected && <small className="selected-file-hint">Audio-only file selected — your project videos will be included automatically.</small>}
        <div className="generation-action-row"><span className={`transcription-config-badge ${editingPlanConfig?.configured ? "configured" : "missing"}`}>{editingPlanConfig?.configured ? `${editingPlanConfig.provider} · ${editingPlanConfig.model}` : "AI Setup Required"}</span>
          <button type="button" className="generate-plan-button prominent-generate" onClick={onGeneratePlan} disabled={generationBusy || !editingPlanConfig?.configured || !hasGenerationContext || editingInstruction.trim().length < 5 || assets.length === 0 || (selectedMediaOnly && (!selectedAsset || audioOnlySelected))}>
            {generationBusy && <span className="inline-spinner" aria-hidden="true" />}{generationBusy ? "Generating Plan…" : editingPlanConfig?.configured && hasGenerationContext ? "Generate Editing Plan" : "Requires API Credits"}
          </button>
        </div>
        {generationFeedback && (generationFeedback.startsWith("Plan generated") || generationFeedback.startsWith("Plan request queued") ? <p className="callout success action-outcome" role="status">{generationFeedback}</p> : <ErrorNotice message={generationFeedback} compact />)}
      </section>}
    </div>
  );
}
