import { memo, useMemo, useState } from "react";
import type {
  Asset,
  Job,
  PinnedSceneNote,
  VisualAnalysis,
  VisualConfig,
  VisualScene,
  VisualSearchResult,
} from "../types";
import { formatDuration, timecode } from "../types";

type SceneFilter = "all" | "speech" | "silent" | "text" | "moments";

type SceneDescriptionsProps = {
  selectedAsset: Asset;
  visualConfig: VisualConfig | null;
  visualAnalysis: VisualAnalysis | null;
  visualJob: Job | undefined;
  hasKeyframes: boolean;
  visualFrames: Record<string, string>;
  visualSearch: string;
  onVisualSearchChange: (value: string) => void;
  visualSearchResults: VisualSearchResult[];
  onSelectAsset: (assetId: string) => void;
  onStartAnalysis: () => void;
  onRetryJob: (jobId: string) => void;
  pinnedSceneIds: string[];
  onTogglePinScene: (scene: PinnedSceneNote) => void;
};

export const SceneDescriptions = memo(function SceneDescriptions({
  selectedAsset,
  visualConfig,
  visualAnalysis,
  visualJob,
  hasKeyframes,
  visualFrames,
  visualSearch,
  onVisualSearchChange,
  visualSearchResults,
  onSelectAsset,
  onStartAnalysis,
  onRetryJob,
  pinnedSceneIds,
  onTogglePinScene,
}: SceneDescriptionsProps) {
  const [filter, setFilter] = useState<SceneFilter>("all");
  const [sceneTextFilter, setSceneTextFilter] = useState("");
  const [lightboxScene, setLightboxScene] = useState<{ scene: VisualScene; src: string } | null>(null);

  const scenes = visualAnalysis?.scenes ?? [];

  const stats = useMemo(() => {
    const withSpeech = scenes.filter((s) => s.speech_present === true).length;
    const silent = scenes.filter((s) => s.speech_present === false).length;
    const withText = scenes.filter((s) => s.on_screen_text.length > 0).length;
    const withMoments = scenes.filter((s) => s.editing_moments.length > 0).length;
    const totalCoverage = scenes.reduce((sum, s) => sum + Math.max(0, s.end_seconds - s.start_seconds), 0);
    return { withSpeech, silent, withText, withMoments, totalCoverage };
  }, [scenes]);

  const filteredScenes = useMemo(() => {
    const q = sceneTextFilter.trim().toLocaleLowerCase();
    return scenes.filter((scene) => {
      if (filter === "speech" && scene.speech_present !== true) return false;
      if (filter === "silent" && scene.speech_present !== false) return false;
      if (filter === "text" && scene.on_screen_text.length === 0) return false;
      if (filter === "moments" && scene.editing_moments.length === 0) return false;
      if (!q) return true;
      const haystack = [
        scene.description,
        scene.framing,
        scene.spoken_text,
        ...scene.subjects,
        ...scene.objects,
        ...scene.actions,
        ...scene.visual_events,
        ...scene.on_screen_text,
        ...scene.editing_moments,
      ]
        .join(" ")
        .toLocaleLowerCase();
      return haystack.includes(q);
    });
  }, [scenes, filter, sceneTextFilter]);

  const actionLabel =
    visualAnalysis?.status === "completed"
      ? "Analysis complete"
      : visualAnalysis?.status === "processing" || visualAnalysis?.status === "queued"
        ? "Analyzing scenes…"
        : visualAnalysis?.status === "failed"
          ? "Retry visual analysis"
          : hasKeyframes
            ? "Analyze selected video"
            : "Waiting for local keyframes";

  return (
    <section className="transcript-panel analysis-panel visual-panel">
      <header className="transcript-header">
        <div>
          <p className="eyebrow">STEP 2B · VISUAL REVIEW</p>
          <h2>Scene descriptions</h2>
          <p className="section-help">
            Every detected scene is broken down into subjects, actions, framing, on-screen text, speech overlap, and editing moments. Click <strong>Use in prompt</strong> on any scene to reference it in Step 3.
          </p>
        </div>
        <span className={`transcription-config-badge ${visualConfig?.configured ? "configured" : "missing"}`}>
          {visualConfig?.configured ? `${visualConfig.provider} · ${visualConfig.model}` : "API key required"}
        </span>
        <button
          onClick={() => (visualAnalysis?.status === "failed" && visualJob ? onRetryJob(visualJob.id) : onStartAnalysis())}
          disabled={
            !visualConfig?.configured ||
            !hasKeyframes ||
            visualAnalysis?.status === "processing" ||
            visualAnalysis?.status === "queued"
          }
        >
          {actionLabel}
        </button>
      </header>

      {!visualConfig?.configured && (
        <p className="callout warning">
          Visual analysis requires <code>OPENAI_API_KEY</code> in a Windows environment variable or the project <code>.env</code> file. Once set and restarted, each scene keyframe will be analyzed here automatically when you click <strong>Analyze selected video</strong>.
        </p>
      )}

      {visualAnalysis?.error && (
        <p className="error" role="alert">
          {visualAnalysis.error}
        </p>
      )}

      {visualAnalysis && (
        <div className="scene-summary-strip">
          <div>
            <small>Status</small>
            <strong className={`inline-status ${visualAnalysis.status}`}>{visualAnalysis.status}</strong>
          </div>
          <div>
            <small>Scenes analyzed</small>
            <strong>{scenes.length}</strong>
          </div>
          <div>
            <small>Coverage</small>
            <strong>{formatDuration(stats.totalCoverage)}</strong>
          </div>
          <div>
            <small>With speech / Silent</small>
            <strong>
              {stats.withSpeech} / {stats.silent}
            </strong>
          </div>
          <div>
            <small>Sampling</small>
            <strong>
              Every {visualConfig?.sample_every ?? 1} scene (max {visualConfig?.max_frames ?? 80})
            </strong>
          </div>
        </div>
      )}

      {scenes.length > 0 && (
        <div className="scene-toolbar">
          <div className="filter-chips" role="tablist" aria-label="Filter analyzed scenes">
            <button
              type="button"
              className={`chip ${filter === "all" ? "active" : ""}`}
              onClick={() => setFilter("all")}
            >
              All ({scenes.length})
            </button>
            <button
              type="button"
              className={`chip ${filter === "speech" ? "active" : ""}`}
              onClick={() => setFilter("speech")}
            >
              With speech ({stats.withSpeech})
            </button>
            <button
              type="button"
              className={`chip ${filter === "silent" ? "active" : ""}`}
              onClick={() => setFilter("silent")}
            >
              Silent / B-roll ({stats.silent})
            </button>
            <button
              type="button"
              className={`chip ${filter === "text" ? "active" : ""}`}
              onClick={() => setFilter("text")}
            >
              On-screen text ({stats.withText})
            </button>
            <button
              type="button"
              className={`chip ${filter === "moments" ? "active" : ""}`}
              onClick={() => setFilter("moments")}
            >
              Key moments ({stats.withMoments})
            </button>
          </div>
          <input
            className="transcript-search compact-search"
            type="search"
            placeholder="Filter scenes in this video…"
            value={sceneTextFilter}
            onChange={(event) => setSceneTextFilter(event.target.value)}
          />
        </div>
      )}

      {scenes.length === 0 && (
        <div className="empty compact-empty">
          <strong>No scene descriptions yet for {selectedAsset.filename}</strong>
          <span>
            {hasKeyframes
              ? "Local keyframes are ready. Configure OPENAI_API_KEY and click Analyze selected video to populate detailed scene breakdowns."
              : "Import and finish local FFmpeg analysis on this video to extract scene keyframes first."}
          </span>
        </div>
      )}

      {scenes.length > 0 && filteredScenes.length === 0 && (
        <div className="empty compact-empty">
          <strong>No scenes match your current filter</strong>
          <span>Try switching back to All or clearing the search box.</span>
        </div>
      )}

      <div className="scene-grid">
        {filteredScenes.map((scene) => {
          const frameKey = `${selectedAsset.id}:${scene.scene_index}`;
          const frameSrc = visualFrames[frameKey];
          const duration = Math.max(0, scene.end_seconds - scene.start_seconds);
          const pinId = `${selectedAsset.id}:${scene.scene_index}`;
          const isPinned = pinnedSceneIds.includes(pinId);
          const confidencePct = scene.confidence !== null ? Math.round(scene.confidence * 100) : null;

          return (
            <article className={`visual-scene-card ${isPinned ? "pinned" : ""}`} key={scene.scene_index}>
              <div className="visual-scene-frame-wrap">
                <div className="scene-number-badge">Scene {String(scene.scene_index + 1).padStart(2, "0")}</div>
                {frameSrc ? (
                  <button
                    type="button"
                    className="frame-button"
                    onClick={() => setLightboxScene({ scene, src: frameSrc })}
                    title="Click to enlarge keyframe"
                  >
                    <img src={frameSrc} alt={`Scene ${scene.scene_index + 1} at ${timecode(scene.frame_timestamp_seconds)}`} />
                  </button>
                ) : (
                  <div className="visual-scene-frame">Frame unavailable</div>
                )}
                <div className="scene-timing-bar">
                  <time>
                    {timecode(scene.start_seconds)} – {timecode(scene.end_seconds)}
                  </time>
                  <span>{formatDuration(duration)}</span>
                </div>
              </div>

              <div className="visual-scene-body">
                <div className="scene-top-row">
                  <span className="sampled-note">Keyframe sampled at {timecode(scene.frame_timestamp_seconds)}</span>
                  <button
                    type="button"
                    className={`tiny ${isPinned ? "accent-active" : "secondary"}`}
                    onClick={() =>
                      onTogglePinScene({
                        id: pinId,
                        assetName: selectedAsset.filename,
                        sceneIndex: scene.scene_index,
                        startSeconds: scene.start_seconds,
                        endSeconds: scene.end_seconds,
                        description: scene.description,
                      })
                    }
                  >
                    {isPinned ? "Pinned to prompt ✓" : "+ Use in prompt"}
                  </button>
                </div>

                <div className="scene-block">
                  <h4>What happens in this scene</h4>
                  <p className="scene-description-text">{scene.description}</p>
                </div>

                <div className="scene-meta-grid">
                  {scene.subjects.length > 0 && (
                    <div className="scene-block">
                      <h4>Subjects</h4>
                      <div className="tag-list subjects">
                        {scene.subjects.map((value) => (
                          <span key={`s:${value}`}>{value}</span>
                        ))}
                      </div>
                    </div>
                  )}
                  {scene.actions.length > 0 && (
                    <div className="scene-block">
                      <h4>Actions</h4>
                      <div className="tag-list actions">
                        {scene.actions.map((value) => (
                          <span key={`a:${value}`}>{value}</span>
                        ))}
                      </div>
                    </div>
                  )}
                  {scene.objects.length > 0 && (
                    <div className="scene-block">
                      <h4>Objects &amp; props</h4>
                      <div className="tag-list objects">
                        {scene.objects.map((value) => (
                          <span key={`o:${value}`}>{value}</span>
                        ))}
                      </div>
                    </div>
                  )}
                  {scene.framing && (
                    <div className="scene-block">
                      <h4>Camera / framing</h4>
                      <div className="tag-list framing">
                        <span>{scene.framing}</span>
                      </div>
                    </div>
                  )}
                </div>

                {scene.visual_events.length > 0 && (
                  <p className="scene-detail-line">
                    <strong>Visual events:</strong> {scene.visual_events.join(" · ")}
                  </p>
                )}

                {scene.on_screen_text.length > 0 && (
                  <div className="scene-callout text">
                    <strong>On-screen text detected:</strong> {scene.on_screen_text.join(" · ")}
                  </div>
                )}

                {scene.editing_moments.length > 0 && (
                  <div className="scene-callout moment">
                    <strong>Suggested editing moments:</strong> {scene.editing_moments.join(" · ")}
                  </div>
                )}

                <div className="scene-footer-row">
                  <div className={`speech-pill ${scene.speech_present === true ? "has-speech" : scene.speech_present === false ? "is-silent" : ""}`}>
                    <strong>
                      {scene.speech_present === null
                        ? "Speech: No transcript yet"
                        : scene.speech_present
                          ? "Spoken during scene:"
                          : "Silent / B-roll candidate"}
                    </strong>
                    {scene.speech_present && <span> “{scene.spoken_text}”</span>}
                  </div>
                  {confidencePct !== null && (
                    <div className="confidence-meter" title="Model visual clarity estimate">
                      <small>Clarity {confidencePct}%</small>
                      <div className="meter-track">
                        <div className="meter-fill" style={{ width: `${confidencePct}%` }} />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </article>
          );
        })}
      </div>

      <div className="visual-search">
        <h3>Search across all analyzed footage</h3>
        <input
          className="transcript-search"
          type="search"
          placeholder="Search subjects, objects, actions, descriptions, or spoken words…"
          value={visualSearch}
          onChange={(event) => onVisualSearchChange(event.target.value)}
        />
        {visualSearch && (
          <ul className="search-results-list">
            {visualSearchResults.map((result, index) => (
              <li key={`${result.asset_id}:${result.scene.scene_index}:${index}`}>
                <button type="button" className="tiny secondary" onClick={() => onSelectAsset(result.asset_id)}>
                  <strong>{result.filename}</strong> · {timecode(result.scene.start_seconds)} — {result.scene.description}
                </button>
              </li>
            ))}
            {visualSearchResults.length === 0 && <li className="muted">No matching analyzed scenes.</li>}
          </ul>
        )}
      </div>

      {lightboxScene && (
        <div className="lightbox-backdrop" onClick={() => setLightboxScene(null)} role="dialog" aria-modal="true">
          <div className="lightbox-card" onClick={(event) => event.stopPropagation()}>
            <header>
              <strong>
                Scene {lightboxScene.scene.scene_index + 1} · {timecode(lightboxScene.scene.start_seconds)} –{" "}
                {timecode(lightboxScene.scene.end_seconds)}
              </strong>
              <button type="button" className="tiny secondary" onClick={() => setLightboxScene(null)}>
                Close
              </button>
            </header>
            <img src={lightboxScene.src} alt={lightboxScene.scene.description} />
            <p>{lightboxScene.scene.description}</p>
          </div>
        </div>
      )}
    </section>
  );
});
