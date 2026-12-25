import { contextBridge, ipcRenderer } from "electron";
import type { BackendStatus, EditingEngineStatus } from "../shared/types";

export type ElectronApi = {
  getBackendStatus: () => Promise<BackendStatus>;
  controlWindow: (action: "minimize" | "toggle-maximize" | "close") => Promise<void>;
  getEditingEngineStatus: () => Promise<EditingEngineStatus>;
  selectMedia: (mode: "files" | "folder") => Promise<string[]>;
  selectRenderPath: (kind: "audio" | "music-folder" | "lut" | "logo" | "video") => Promise<string>;
  mediaRequest: <T>(route: string, method?: string, body?: unknown, timeoutMs?: number) => Promise<T>;
  getThumbnail: (assetId: string) => Promise<string | null>;
  getVisualFrame: (projectId: string, assetId: string, sceneIndex: number) => Promise<string | null>;
  copyOutputPath: (outputPath: string) => Promise<void>;
  openOutputFolder: (outputPath: string) => Promise<void>;
};

const api: ElectronApi = {
  getBackendStatus: () => ipcRenderer.invoke("backend:get-status"),
  controlWindow: action => ipcRenderer.invoke("window:control", action),
  getEditingEngineStatus: () => ipcRenderer.invoke("editing-engine:get-status"),
  selectMedia: mode => ipcRenderer.invoke("media:select", mode),
  selectRenderPath: kind => ipcRenderer.invoke("render:select-path", kind),
  mediaRequest: (route, method = "GET", body, timeoutMs) => ipcRenderer.invoke("media:request", route, method, body, timeoutMs),
  getThumbnail: assetId => ipcRenderer.invoke("media:thumbnail", assetId),
  getVisualFrame: (projectId, assetId, sceneIndex) => ipcRenderer.invoke("media:visual-frame", projectId, assetId, sceneIndex),
  copyOutputPath: outputPath => ipcRenderer.invoke("delivery:copy-path", outputPath),
  openOutputFolder: outputPath => ipcRenderer.invoke("delivery:open-folder", outputPath),
};

contextBridge.exposeInMainWorld("electronApi", api);
