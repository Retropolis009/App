import { Img, OffthreadVideo, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { CSSProperties, FC } from "react";
import { brandThemes, type BrandThemeId } from "./brandThemes";
import { captionPresets, type CaptionPresetId } from "./captionPresets";

export type ReelWord = { text: string; start_s: number; end_s: number };
export type ReelProps = {
  baseVideoPath: string;
  words: ReelWord[];
  brandTheme: BrandThemeId;
  captionPreset: CaptionPresetId;
  hookText: string;
  logoPath: string;
  showWaveform: boolean;
  durationInFrames: number;
  fps: number;
  width: number;
  height: number;
};

const localFileUrl = (path: string) => path.startsWith("file://") ? path : `file:///${path.replace(/\\/g, "/").replace(/^\//, "")}`;

export const ReelComposition: FC<ReelProps> = ({ baseVideoPath, words, brandTheme, captionPreset, hookText, logoPath, showWaveform }) => {
  const frame = useCurrentFrame();
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const theme = brandThemes[brandTheme] ?? brandThemes.the_pod_studio;
  const preset = captionPresets[captionPreset] ?? captionPresets.editorial_mixed;
  const seconds = frame / fps;
  const activeWordIndex = preset.casing === "none" && captionPreset === "off" ? -1 : words.findIndex((word) => seconds >= word.start_s && seconds < word.end_s);
  const burstStart = activeWordIndex < 0 ? -1 : Math.floor(activeWordIndex / 3) * 3;
  const burst = burstStart < 0 ? [] : words.slice(burstStart, burstStart + 3);
  const activeProgress = activeWordIndex < 0 ? 0 : spring({ frame: Math.max(0, frame - Math.floor(words[activeWordIndex].start_s * fps)), fps, config: { damping: 13, stiffness: 220, mass: 0.55 } });
  const barWidth = interpolate(frame, [0, Math.max(1, durationInFrames - 1)], [0, 100], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const hookOpacity = interpolate(frame, [0, 8, 3 * fps - 8, 3 * fps], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

  return <div style={{ position: "absolute", inset: 0, background: theme.background, overflow: "hidden", color: theme.foreground }}>
    <OffthreadVideo src={localFileUrl(baseVideoPath)} style={{ width, height, objectFit: "cover" }} />
    <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: Math.max(5, height * 0.004), background: "rgba(255,255,255,.22)" }}>
      <div style={{ height: "100%", width: `${barWidth}%`, background: theme.primary }} />
    </div>
    {logoPath && <div style={{ position: "absolute", top: height * 0.045, [theme.logoCorner]: width * 0.055, width: width * 0.14, height: width * 0.14, borderRadius: theme.logoShape === "circle" ? "50%" : 18, background: "rgba(15,15,18,.58)", border: `2px solid ${theme.primary}`, display: "grid", placeItems: "center", padding: 8, overflow: "hidden" } as CSSProperties}>
      <Img src={localFileUrl(logoPath)} style={{ width: "100%", height: "100%", objectFit: "contain", opacity: 0.78 }} />
    </div>}
    {hookText.trim() && frame < 3 * fps && <div style={{ position: "absolute", top: height * 0.105, left: "8%", right: "8%", display: "flex", justifyContent: "center", opacity: hookOpacity, transform: `translateY(${interpolate(hookOpacity, [0, 1], [12, 0])}px)` }}>
      <div style={{ maxWidth: "100%", borderRadius: 999, background: "rgba(14,14,18,.78)", border: `1px solid ${theme.primary}`, padding: `${height * 0.012}px ${width * 0.05}px`, color: "#fff", fontFamily: "Arial, sans-serif", fontSize: width * 0.045, fontWeight: 750, textAlign: "center", boxShadow: "0 8px 32px rgba(0,0,0,.32)" }}>{hookText}</div>
    </div>}
    {captionPreset !== "off" && burst.length > 0 && <div style={{ position: "absolute", left: "7%", right: "7%", bottom: "24%", display: "flex", flexWrap: "wrap", justifyContent: "center", alignItems: "center", gap: width * 0.012, textAlign: "center", fontFamily: preset.fontFamily, fontSize: width * (captionPreset === "clean_minimal" ? 0.052 : 0.066), fontWeight: captionPreset === "clean_minimal" ? 500 : 800, lineHeight: 1.1, letterSpacing: preset.letterSpacing, textTransform: preset.casing, textShadow: "0 3px 16px rgba(0,0,0,.8)" }}>
      {burst.map((word, index) => {
        const globalIndex = burstStart + index;
        const active = globalIndex === activeWordIndex;
        const scale = active ? 0.88 + activeProgress * 0.12 : 1;
        const pillStyle: CSSProperties = preset.pill && active ? { background: theme.primary, borderRadius: 12, padding: "0.12em 0.3em" } : {};
        return <span key={`${globalIndex}-${word.start_s}`} style={{ opacity: active ? 1 : 0.78, color: active && !preset.pill ? theme.secondary : "#fff", fontFamily: active && preset.activeFontFamily ? preset.activeFontFamily : preset.fontFamily, fontStyle: active && preset.italic ? "italic" : "normal", transform: `scale(${scale})`, ...pillStyle }}>{word.text}</span>;
      })}
    </div>}
    {showWaveform && brandTheme === "the_audio_studio" && <div style={{ position: "absolute", left: "12%", right: "12%", bottom: "12%", height: height * 0.045, display: "flex", alignItems: "center", justifyContent: "center", gap: 5, opacity: 0.7 }}>
      {Array.from({ length: 40 }, (_, index) => <span key={index} style={{ width: Math.max(3, width * 0.004), height: `${28 + Math.abs(Math.sin(index * 1.7 + frame / 8)) * 68}%`, borderRadius: 9, background: theme.primary }} />)}
    </div>}
  </div>;
};
