import { app, BrowserWindow, ipcMain, dialog, shell, clipboard } from "electron";
import path from "node:path";
import { stat } from "node:fs/promises";
import { appConfig } from "../shared/config";
import { getBackendStatus, startBackend, stopBackend, getEditingEngineStatus, mediaRequest, getThumbnailData, getVisualFrameData } from "./backend";

let mainWindow: BrowserWindow | null = null;

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: 800,
    minHeight: 600,
    frame: false,
    titleBarStyle: "hidden",
    show: false,
    title: "ThePodProduction",
    webPreferences: {
      preload: path.join(__dirname, "..", "preload", "index.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow?.maximize();
    mainWindow?.show();
  });

  const devServerUrl = process.env.VITE_DEV_SERVER_URL;
  if (devServerUrl) {
    void mainWindow.loadURL(devServerUrl);
  } else {
    void mainWindow.loadFile(
      path.join(app.getAppPath(), "dist", "renderer", "index.html"),
    );
  }

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.handle("backend:get-status", () => getBackendStatus());
ipcMain.handle("window:control", (_event, action: "minimize" | "toggle-maximize" | "close") => {
  if (!mainWindow) return;
  if (action === "minimize") mainWindow.minimize();
  else if (action === "toggle-maximize") mainWindow.isMaximized() ? mainWindow.unmaximize() : mainWindow.maximize();
  else mainWindow.close();
});
ipcMain.handle("editing-engine:get-status", () => getEditingEngineStatus());
ipcMain.handle("media:select", async (_event, mode: "files" | "folder") => {
  const result = await dialog.showOpenDialog({ properties: mode === "folder" ? ["openDirectory"] : ["openFile", "multiSelections"], filters: [{ name: "Media", extensions: ["mp4", "mov", "mxf", "avi", "m4v", "mkv", "webm", "wav", "mp3", "m4a", "aac", "flac", "ogg", "wma", "aiff"] }] });
  return result.canceled ? [] : result.filePaths;
});
ipcMain.handle("render:select-path", async (_event, kind: "audio" | "music-folder" | "lut" | "logo" | "video") => {
  if (kind === "music-folder") {
    const result = await dialog.showOpenDialog({ properties: ["openDirectory"] });
    return result.canceled ? "" : result.filePaths[0] ?? "";
  }
  const extensions = kind === "audio" ? ["mp3", "wav", "m4a", "aac", "flac", "ogg", "wma", "aiff"] : kind === "lut" ? ["cube"] : kind === "logo" ? ["png"] : ["mp4", "mov", "mxf", "avi", "m4v", "mkv", "webm"];
  const result = await dialog.showOpenDialog({ properties: ["openFile"], filters: [{ name: kind === "lut" ? "Color LUT" : kind === "logo" ? "PNG Logo" : kind === "audio" ? "Audio" : "Video", extensions }] });
  return result.canceled ? "" : result.filePaths[0] ?? "";
});
ipcMain.handle("media:request", (_event, route: string, method: string, body?: unknown, timeoutMs?: number) => {
  if (!["/media/", "/editing-engine/", "/quality/"].some(prefix => route.startsWith(prefix))) throw new Error("Invalid local API route.");
  return mediaRequest(route, method, body, timeoutMs);
});
ipcMain.handle("delivery:copy-path", (_event, outputPath: string) => {
  if (typeof outputPath !== "string" || !path.isAbsolute(outputPath)) throw new Error("Invalid export file path.");
  clipboard.writeText(outputPath);
});
ipcMain.handle("delivery:open-folder", async (_event, outputPath: string) => {
  if (typeof outputPath !== "string" || !path.isAbsolute(outputPath)) throw new Error("Invalid export file path.");
  const file = await stat(outputPath);
  if (!file.isFile()) throw new Error("Export path is not a file.");
  const error = await shell.openPath(path.dirname(outputPath));
  if (error) throw new Error(error);
});
ipcMain.handle("media:thumbnail", (_event, assetId: string) => getThumbnailData(assetId));
ipcMain.handle("media:visual-frame", (_event, projectId: string, assetId: string, sceneIndex: number) => getVisualFrameData(projectId, assetId, sceneIndex));

app.on("ready", () => {
  void startBackend();
  createWindow();
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

let shutdownComplete = false;
app.on("before-quit", event => {
  if (shutdownComplete) return;
  event.preventDefault();
  void stopBackend().finally(() => {
    shutdownComplete = true;
    app.quit();
  });
});
