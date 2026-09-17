// Owner health, metrics and problem reports (server: health.py, reports.py; docs/app-health.md).
import type { GameSummary, ServerVersion, UsageSummary } from "./lobby";

export interface OwnerAlert {
  key: string;
  level: "warn" | "error";
  text: string;
}

export interface HealthGame {
  game_id: string;
  owner: string | null;
  running: boolean;
  seats: Record<string, string>;
  human_seats: string[];
  connected: Record<string, number>;
  turn: number;
  age_s: number;
  last_event_age_s: number | null;
  events: number;
  waiting_on: string[];
  errors: number;
  stuck: boolean;
  stuck_flagged: boolean;
  usd: number;
  pilots?: Record<string, { label: string; llm_calls: number; llm_errors: number; gave_up: boolean }>;
  cpu_seats?: string[];
}

export interface HealthView {
  ts: number;
  version?: ServerVersion;
  engine: {
    state: "ready" | "warming" | "down" | "off";
    running?: boolean;
    pid?: number | null;
    uptime_s?: number | null;
    restarts?: number;
    port?: number;
    heap?: Record<string, string>;
    /** The engine fork commit the JVM was built from. */
    pin?: string;
  };
  disk: { free_bytes: number | null; total_bytes: number | null; low: boolean };
  games: HealthGame[];
  stuck_seconds: number;
  recent_errors: { ts: string; t: number; level: string; logger: string; event?: string; msg?: string; game_id?: string; exc?: string; [k: string]: unknown }[];
  errors_10m: number;
  alerts: OwnerAlert[];
  usage: Partial<UsageSummary>;
  notices: { subject: string; text: string; ts: number }[];
}

export interface MetricsDay {
  date: string;
  started: number;
  finished: number;
  aborted: number;
  interrupted: number;
  /** Paused games that came back (game.resumed events) and resumes that diverged. */
  resumed: number;
  diverged: number;
  stuck: number;
  usd: number;
  usd_per_game: number | null;
  ttfd_median_s: number | null;
  ttfd_p90_s: number | null;
  latency_median_ms: number | null;
  llm_calls: number;
  llm_errors: number;
  llm_error_rate: number | null;
  actions: number;
  invalid: number;
  invalid_rate: number | null;
  cache_hit_rate: number | null;
}

export interface MetricsView {
  since: number;
  games: number;
  days: MetricsDay[];
  by_model: Record<string, { calls: number; errors: number; actions: number; invalid: number; invalid_rate: number | null; latency_median_ms: number | null }>;
  anomalies: (GameSummary & { reasons: string[] })[];
}

/** The dropdown: no status · in progress · closed (closed is done for ever and leaves every list). */
export type ReportState = "new" | "in_progress" | "closed";

export interface ReportNote {
  ts: number;
  author: string;
  text: string;
}

export interface ProblemReport {
  id: string;
  ts: number;
  updated?: number;
  game_id: string | null;
  user_id?: string;
  /** Display name, never an email (server: reports.summary). */
  reporter?: string;
  seat: string | null;
  state?: ReportState;
  ship?: boolean;
  labels?: string[];
  external_ref?: string;
  notes?: ReportNote[];
  latest_note?: ReportNote | null;
  note: string;
  expected?: string;
  category?: string;
  cards?: string[];
  /** Where the reporter was (server: health.report_step). */
  step?: { event_seq?: number; request_id?: string; kind?: string; context?: string; turn?: number; phase?: string };
  client: string;
  events: number;
}
