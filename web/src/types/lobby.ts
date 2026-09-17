// The lobby's REST shapes: tables (pods), history, features, account, admin, server status.

/** Who may see a game or table: public = anyone signed in (open, replay,
 *  watch with hands hidden); private = only the people at it and the owner
 *  (docs/multiplayer-pods.md "Visibility"). */
export type Visibility = "public" | "private";

/** A table (pod) as the join page sees it. */
export interface TableSeat {
  seat: string;
  kind: "human" | "ai" | "cpu";
  name: string;
  ready: boolean;
  is_host: boolean;
  you: boolean;
  deck_label: string | null;
  deck: { kind: string; deck_id?: string; precon_id?: string; label?: string } | null;
}
export interface TableView {
  table_id: string;
  code: string;
  status: "open" | "starting" | "playing" | "done";
  /** Private (the default): the code seats invited players and admits no watchers. */
  visibility: Visibility;
  size: number;
  seats: TableSeat[];
  game_id: string | null;
  you_are_host: boolean;
  can_start: string | null;
}

export interface GameSummary {
  game_id: string;
  started: number | null;
  ended: number | null;
  format: string | null;
  seats: { seat: string; label: string; deck: string | null }[];
  turns: number;
  finished: boolean;
  aborted: boolean;
  live: boolean;
  result: string | null;
  winner: string | null;
  usd?: number;
  duration?: number | null;
  owner?: string | null;
  visibility?: Visibility;
  /** The resume model (server: history.resume_state): every game is running,
   *  paused (resumable, or read-only with a reason) or ended. */
  resume?: ResumeState;
}

export interface ResumeState {
  state: "running" | "paused" | "ended";
  resumable: boolean;
  reason: "unseeded" | "cpu_seat" | "overlapped" | "engine_changed" | "diverged" | null;
  why: string;
}

export interface Features {
  /** LLM opponents usable by this account (server switch AND plan). */
  llm: boolean;
  /** The server has LLM opponents but this account's plan doesn't: show the option grayed out. */
  llmLocked?: boolean;
  maintenance?: boolean;
  /** Feature flag: an email on the sign-in screen creates the account and signs in at once. */
  open_signin?: boolean;
}

/** An owner-toggled feature flag (server: flags.py). */
export interface FeatureFlag {
  key: string;
  label: string;
  description: string;
  caution: string;
  default: boolean;
  enabled: boolean;
  updated: number | null;
  updated_by: string;
}

export interface Me {
  user_id: string;
  name: string;
  role: "owner" | "friend";
  email: string;
  budget: null | { daily_usd: number | null; monthly_usd: number | null; today_usd: number; month_usd: number };
  plan: "free" | "pro" | "owner";
  llm_allowed: boolean;
  has_password?: boolean;
}

export interface AdminUser {
  user_id: string;
  email: string;
  name: string;
  role: string;
  plan?: string;
  created: number;
  last_seen?: number;
  total_usd: number;
  today_usd: number;
  month_usd: number;
}

/** What is deployed (server: app._status): the commit, the engine pin, and each seeded artifact's manifest (null = no manifest). */
export interface ServerVersion {
  sha: string;
  engine_pin: string;
  data: Record<string, { source: string | null; source_modified: string | null; rows: number | null; built_at: string | null } | null>;
}

export interface ServerStatus {
  features: Features;
  engine: "ready" | "warming" | "down" | "off";
  games_running: number;
  /** What is deployed: the commit (with -dirty when built from an unclean tree; "dev" from a checkout) and the engine pin. */
  version?: ServerVersion;
}

export interface UsageSummary {
  cache_hit_rate: number | null;
  cache_warning: boolean;
  today_usd: number;
  month_usd: number;
  total_usd: number;
  calls: number;
  by_kind: Record<string, number>;
  by_user: Record<string, number>;
  daily_budget_usd: number | null;
  over_budget: boolean;
  budget_warning: boolean;
}

export interface AccessToken {
  id: string;
  label: string;
  created: number;
  last_used: number | null;
}
