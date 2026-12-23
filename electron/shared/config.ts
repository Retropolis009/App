export const appConfig = {
  backendHost: "127.0.0.1",
  backendPort: 8008,
  backendHealthPath: "/health",
  editingEngineStatusPath: "/editing-engine/status",
  devServerUrl: "http://127.0.0.1:5173",
} as const;

export const backendBaseUrl =
  `http://${appConfig.backendHost}:${appConfig.backendPort}`;
