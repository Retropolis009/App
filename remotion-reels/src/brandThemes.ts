export type BrandThemeId = "the_pod_studio" | "the_audio_studio";

export const brandThemes = {
  the_pod_studio: {
    background: "#141416",
    primary: "#9333EA",
    secondary: "#F5B041",
    foreground: "#FFFFFF",
    logoCorner: "top-right" as const,
    logoShape: "badge" as const,
  },
  the_audio_studio: {
    background: "#141416",
    primary: "#F97316",
    secondary: "#F97316",
    foreground: "#FFFFFF",
    logoCorner: "top-left" as const,
    logoShape: "circle" as const,
  },
} satisfies Record<BrandThemeId, {
  background: string;
  primary: string;
  secondary: string;
  foreground: string;
  logoCorner: "top-left" | "top-right";
  logoShape: "badge" | "circle";
}>;
