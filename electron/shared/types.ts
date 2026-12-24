export type BackendStatus =
  | { state: "starting" }
  | { state: "connected"; service: string; version: string }
  | { state: "disconnected"; message: string };

export type EditingEngineStatus = {
  engine: string;
  connected: boolean;
  version?: string;
  plugin_version?: string;
  plugin_id?: string;
  instance_id?: string;
  project_guid?: string;
  project_name?: string;
  active_sequence_id?: string;
  active_sequence_name?: string;
  sequences?: Array<{ id: string; name: string; videoTracks?: number; audioTracks?: number }>;
  authorized_media_paths?: string[];
  capabilities?: string[];
  message: string;
};
