type ErrorNoticeProps = { message: string; compact?: boolean };

export function ErrorNotice({ message, compact = false }: ErrorNoticeProps) {
  const clean = message.trim();
  const missingJob = /job was not found in this project/i.test(clean);
  const parts = clean.match(/^What happened:\s*(.*?)(?:\.\s*Next:\s*(.*?))?(?:\.\s*(?:Technical details|Details):\s*([\s\S]*))?$/i);
  const stripFfmpegProgress = (text: string) =>
    text
      .split(/\r?\n/)
      .filter((line) => !/^(frame=|fps=|stream_|bitrate=|total_size=|out_time|dup_frames=|drop_frames=|speed=|progress=)/i.test(line.trim()))
      .join("\n")
      .trim();
  const rawHappened = missingJob ? "The selected job is no longer in the current project." : parts?.[1]?.trim() || clean;
  const happened = stripFfmpegProgress(rawHappened) || "FFmpeg could not finish rendering this video.";
  const next = missingJob ? "The project changed or this job was already removed. The job list has been refreshed; retry the action only if the job is still listed." : parts?.[2]?.trim();
  return (
    <section className={`error-notice ${compact ? "compact" : ""}`} role="alert">
      <div><strong>What Happened</strong><p>{happened}</p></div>
      <div><strong>What To Do Next</strong><p>{next || "Review the technical details and try again."}</p></div>
      {!missingJob && <details><summary>Technical Details</summary><pre>{parts?.[3]?.trim() || clean}</pre></details>}
    </section>
  );
}
