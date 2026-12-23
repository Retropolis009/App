import { ChildProcess, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { app } from "electron";
import { appConfig, backendBaseUrl } from "../shared/config";
import { BackendStatus, EditingEngineStatus } from "../shared/types";

let backendProcess: ChildProcess | null = null;
let startupError: string | null = null;
let stopping = false;

function getPythonCommand(): string {
  const root = app.isPackaged ? path.dirname(app.getAppPath()) : app.getAppPath();
  const candidates = [path.join(root, ".venv", "Scripts", "python.exe"), path.join(root, ".venv", "bin", "python")];
  const python = candidates.find(existsSync);
  return python ?? (process.platform === "win32" ? "py" : "python3");
}

export async function startBackend(): Promise<void> {
  if (backendProcess) return;
  stopping = false;
  startupError = null;
  const projectRoot = app.isPackaged ? path.dirname(app.getAppPath()) : app.getAppPath();
  const backendDir = path.join(projectRoot, "backend");
  const child = spawn(getPythonCommand(), ["-m", "uvicorn", "app.main:app", "--app-dir", backendDir, "--host", appConfig.backendHost, "--port", String(appConfig.backendPort), "--log-level", "warning"], {
    env: { ...process.env, VIDEO_APP_DATA_DIR: path.join(app.getPath("userData"), "media-library") },
    cwd: projectRoot, stdio: ["ignore", "pipe", "pipe"], windowsHide: true,
  });
  backendProcess = child;
  let stderr = "";
  child.stdout?.on("data", chunk => console.log(`[backend] ${chunk.toString().trim()}`));
  child.stderr?.on("data", chunk => { stderr = `${stderr}${chunk.toString()}`.slice(-3000); console.error(`[backend] ${chunk.toString().trim()}`); });
  child.on("error", error => { startupError = `Could not start Python backend: ${error.message}`; backendProcess = null; });
  child.on("exit", (code, signal) => {
    if (!stopping) {
      startupError = `Backend exited (code ${code ?? "unknown"}, signal ${signal ?? "none"})${stderr.trim() ? `: ${stderr.trim().slice(-1000)}` : ""}`;
      console.error(startupError);
    }
    backendProcess = null;
  });
  for (let attempt = 0; attempt < 30; attempt += 1) {
    if (!backendProcess) break;
    if ((await getBackendStatus()).state === "connected") return;
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  if (backendProcess) startupError = "Backend did not become healthy within 9 seconds. Check Python and backend dependencies.";
}

export async function mediaRequest<T>(route: string, method = "GET", body?: unknown, timeoutMs = 30000): Promise<T> {
  const boundedTimeout = Math.min(300000, Math.max(1000, Number.isFinite(timeoutMs) ? timeoutMs : 30000));
  const response = await fetch(`${backendBaseUrl}${route}`, { method, headers: body === undefined ? undefined : { "content-type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(boundedTimeout) });
  const payload = await response.json().catch(() => null) as { detail?: string } | null;
  if (!response.ok) throw new Error(payload?.detail ?? `Media service returned HTTP ${response.status}`);
  return payload as T;
}

export async function getThumbnailData(assetId: string): Promise<string | null> {
  const response = await fetch(`${backendBaseUrl}/media/assets/${encodeURIComponent(assetId)}/thumbnail`);
  if (!response.ok) return null;
  const buffer = Buffer.from(await response.arrayBuffer());
  return `data:image/jpeg;base64,${buffer.toString("base64")}`;
}

export async function getVisualFrameData(projectId: string, assetId: string, sceneIndex: number): Promise<string | null> {
  const route = `/media/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/visual-frames/${encodeURIComponent(String(sceneIndex))}`;
  const response = await fetch(`${backendBaseUrl}${route}`);
  if (!response.ok) return null;
  const buffer = Buffer.from(await response.arrayBuffer());
  return `data:image/jpeg;base64,${buffer.toString("base64")}`;
}

export async function getBackendStatus(): Promise<BackendStatus> {
  try {
    const response = await fetch(`${backendBaseUrl}${appConfig.backendHealthPath}`, { signal: AbortSignal.timeout(1200) });
    if (!response.ok) return { state: "disconnected", message: startupError ?? `Backend returned HTTP ${response.status}` };
    const payload = await response.json() as { service?: string; status?: string; version?: string };
    if (payload.status !== "ok") return { state: "disconnected", message: "Backend health check failed" };
    return { state: "connected", service: payload.service ?? "FastAPI backend", version: payload.version ?? "unknown" };
  } catch {
    return { state: "disconnected", message: startupError ?? (backendProcess ? "Backend is starting or not responding" : "Backend process is not running") };
  }
}

export async function getEditingEngineStatus(): Promise<EditingEngineStatus> {
  try {
    const response = await fetch(`${backendBaseUrl}${appConfig.editingEngineStatusPath}`, { signal: AbortSignal.timeout(3000) });
    if (!response.ok) throw new Error(`Backend returned HTTP ${response.status}`);
    return await response.json() as EditingEngineStatus;
  } catch (error) {
    return { engine: "premiere_uxp", connected: false, message: error instanceof Error ? error.message : "Could not reach the Premiere UXP bridge." };
  }
}

export async function stopBackend(): Promise<void> {
  stopping = true;
  if (!backendProcess) return;
  const child = backendProcess;
  backendProcess = null;
  if (child.exitCode !== null) return;
  await new Promise<void>(resolve => {
    const timer = setTimeout(() => {
      if (child.exitCode === null) child.kill();
      resolve();
    }, 3000);
    child.once("exit", () => { clearTimeout(timer); resolve(); });
    child.kill();
  });
}
