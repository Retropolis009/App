/// <reference types="vite/client" />

import type { BackendStatus, EditingEngineStatus } from "../electron/shared/types";

declare global {
  interface Window {
    electronApi: {
      getBackendStatus(): Promise<BackendStatus>;
      controlWindow(action: "minimize" | "toggle-maximize" | "close"): Promise<void>;
      getEditingEngineStatus(): Promise<EditingEngineStatus>;
      selectMedia(mode: "files" | "folder"): Promise<string[]>;
      selectRenderPath(kind: "audio" | "music-folder" | "lut" | "logo" | "video"): Promise<string>;
      mediaRequest<T>(route: string, method?: string, body?: unknown, timeoutMs?: number): Promise<T>;
      getThumbnail(assetId: string): Promise<string | null>;
      getVisualFrame(projectId: string, assetId: string, sceneIndex: number): Promise<string | null>;
      copyOutputPath(outputPath: string): Promise<void>;
      openOutputFolder(outputPath: string): Promise<void>;
    };
  }
}
