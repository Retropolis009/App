export type CaptionPresetId = "editorial_mixed" | "bold_condensed" | "clean_minimal" | "handwritten_accent" | "brand_pill" | "off";

export const captionPresets: Record<CaptionPresetId, {
  fontFamily: string;
  casing: "none" | "upper" | "lower";
  activeFontFamily?: string;
  italic?: boolean;
  pill?: boolean;
  letterSpacing: number;
}> = {
  editorial_mixed: { fontFamily: "Inter, Arial, sans-serif", casing: "none", activeFontFamily: "Georgia, 'Times New Roman', serif", italic: true, letterSpacing: 0.2 },
  bold_condensed: { fontFamily: "Impact, 'Arial Narrow', sans-serif", casing: "upper", letterSpacing: 1.1 },
  clean_minimal: { fontFamily: "Arial, sans-serif", casing: "lower", letterSpacing: 1.5 },
  handwritten_accent: { fontFamily: "Arial, sans-serif", casing: "none", activeFontFamily: "'Segoe Print', 'Comic Sans MS', cursive", letterSpacing: 0.3 },
  brand_pill: { fontFamily: "Montserrat, Arial, sans-serif", casing: "none", pill: true, letterSpacing: 0.1 },
  off: { fontFamily: "Arial, sans-serif", casing: "none", letterSpacing: 0 },
};
