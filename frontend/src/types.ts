export type VoiceState = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface InterfaceInfo {
  id: number;
  device: string;
  name: string;
  link_state: string;
  speed: string;
  duplex: string;
  crc_errors: number;
  packet_drops: number;
  sfp_flag: string;
  rx_dbm: number;
  updated_at: string;
}

export interface DeviceInfo {
  name: string;
  role: string;
  rack: string;
  mgmt_ip: string;
  status: string;
  interfaces: InterfaceInfo[];
}

export interface AlertInfo {
  id: number;
  device: string;
  interface: string;
  severity: string;
  code: string;
  message: string;
  created_at: string;
}

export interface TicketInfo {
  id: string;
  device: string;
  summary: string;
  priority: 'P1' | 'P2' | 'P3' | 'P4' | string;
  status: string;
  external_id?: string;
  external_url?: string;
  provider?: string;
  sync_status?: 'synced' | 'pending' | string;
  created_at: string;
  updated_at: string;
}

export interface IncidentLogEntry {
  id: number;
  ticket_id: string;
  note: string;
  author: string;
  created_at: string;
}

export interface AuditLogEntry {
  id: number;
  who: string;
  what: string;
  details: string;
  transcript_snippet: string;
  status: string;
  provider?: string;
  request_id?: string;
  latency_ms?: number;
  created_at: string;
}

export interface PendingAction {
  action_id: string;
  tool_name: string;
  args: Record<string, unknown>;
  summary_text: string;
  staged_at: string;
}

export interface ConsoleState {
  devices: DeviceInfo[];
  alerts: AlertInfo[];
  tickets: TicketInfo[];
  incident_log: IncidentLogEntry[];
  audit_log: AuditLogEntry[];
  pending_action: PendingAction | null;
  ticket_provider?: string;
  pending_sync_count?: number;
}

export interface TranscriptEntry {
  id: string;
  role: 'user' | 'assistant' | 'tool';
  text: string;
  lang: 'EN' | 'हिंदी' | 'मराठी' | string;
  timestamp: string;
  toolName?: string;
  toolStatus?: string;
}

export interface TurnLatencyPoint {
  turn: number;
  latency_ms: number;
  interrupted?: boolean;
}

export interface MetricsSummary {
  total_turns: number;
  last_latency_ms: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  interruption_count: number;
  tool_calls: number;
  tool_success: number;
  tool_success_rate_pct: number;
  confirmations: number;
  confirmed_writes: number;
  cancelled_writes: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_audio_input_sec: number;
  total_audio_output_sec: number;
  avg_task_duration_sec: number;
  manual_baseline_minutes: number;
  time_saved_sec: number;
  speedup_pct: number;
  rates: {
    price_input_token_per_1m: number;
    price_output_token_per_1m: number;
    price_audio_input_per_min: number;
    price_audio_output_per_min: number;
  };
  total_cost_usd: number;
  cost_per_interaction_usd: number;
  turns: Array<{
    id: number;
    session_id: string;
    turn_index: number;
    latency_ms: number;
    interrupted: number;
    tool_calls: number;
    tool_success: number;
    confirmations: number;
    input_tokens: number;
    output_tokens: number;
    audio_input_sec: number;
    audio_output_sec: number;
    task_duration_sec: number;
    created_at: string;
  }>;
}
