import { useEffect, useState } from "react";
import type { Asset, Job } from "../types";

type Usage = { input_tokens: number; output_tokens: number; minutes: number; estimated_usd: number };
type Summary = { steps: Record<string, Usage>; by_asset: Record<string, Usage>; estimated_total_usd: number; calls: number };

export function UsageSummary({ projectId, jobs, assets }: { projectId: string; jobs: Job[]; assets: Asset[] }) {
  const [summary, setSummary] = useState<Summary | null>(null);
  useEffect(() => {
    if (!projectId) return;
    let active = true;
    void window.electronApi.mediaRequest<Summary>(`/media/projects/${projectId}/usage`).then((value) => { if (active) setSummary(value); }).catch(() => undefined);
    return () => { active = false; };
  }, [projectId, jobs]);
  if (!summary || summary.calls === 0) return null;
  return <aside className="usage-summary" aria-label="Estimated API usage">
    <strong>Estimated AI usage</strong>
    {Object.entries(summary.steps).map(([step, values]) => values.estimated_usd > 0 || values.minutes > 0 || values.input_tokens > 0 ? <span key={step}>Step {step}: {values.minutes > 0 ? `${values.minutes.toFixed(1)} min · ` : ""}${(values.input_tokens + values.output_tokens).toLocaleString()} tokens · ${values.estimated_usd.toFixed(4)} USD</span> : null)}
    {Object.entries(summary.by_asset).map(([assetId, values]) => <span key={assetId}>{assetId === "project-level" ? "Plan generation" : assets.find((asset) => asset.id === assetId)?.filename ?? "Media"}: {values.minutes > 0 ? `${values.minutes.toFixed(1)} min · ` : ""}${values.estimated_usd.toFixed(4)} USD</span>)}
    <b>Total: ${summary.estimated_total_usd.toFixed(4)} USD</b>
    <small>Approximate from media minutes and API usage tokens; confirm billing in OpenAI Platform.</small>
  </aside>;
}
