// WS + REST protocol shapes. Server is the source of truth.

export interface GameEvent {
  seq: number;
  ts: number;
  type: string;
  seat?: string;
  data: Record<string, unknown>;
}

// What on the board an option refers to (server: bridge_protocol._choice_ref).
export interface OptionRef {
  card?: string; // bridge stable id, matches BoardCard.id
  /** Exact card name (abilities: their source card) — the card sheet key for
   *  options whose card isn't on the board (library search, graveyard picks). */
  name?: string;
  player?: string; // player name (targets)
  kind: string; // cast | land | activate | attacker | blocker | target | permanent | card | tap_source | mana_source
  can_block?: string[]; // blockers: attacker ids this creature may legally block (engine-computed)
}

export interface DecisionOption {
  id: string;
  label: string;
  detail?: string;
  ref?: OptionRef;
}

// Interaction the client should offer (server: bridge_protocol.decision_kind).
export type DecisionKind = "priority" | "attackers" | "blockers" | "target" | "mana" | "confirm" | "amount" | "multi_amount" | "pile" | "choice";

export interface DecisionRequest {
  request_id: string;
  message: string;
  options: DecisionOption[];
  kind?: DecisionKind;
  multi?: boolean;
  context?: string;
  required?: boolean;
  can_cancel?: boolean;
  combat_phase?: string;
  note?: string;
  incoming_attackers?: { id?: string; name?: string }[];
  already_attacking?: string[];
  /** amount: the bounds for the number input; pile: the two piles' card names. */
  min?: number;
  max?: number;
  pile1?: string[];
  pile2?: string[];
  /** multi_amount: one stepper per item, and a total the engine holds you to (server: bridge_protocol.decision_meta). */
  items?: { description: string; min: number; max: number; default: number }[];
  total_min?: number;
  total_max?: number;
  /** Top of stack first (server: bridge_protocol._stack_item). Bare strings
   *  are what older games recorded — render those name-only. */
  stack?: (string | StackItem)[];
}

/** One object on the stack (spell or ability), as the priority event records it. */
export interface StackItem {
  id?: string;
  name: string;
  /** For a triggered/activated ability: the card the ability belongs to. */
  source_card?: string;
  ability_text?: string;
  /** Controller's display name. */
  owner?: string;
  targets?: { id?: string; name: string }[];
}

export type ServerMessage =
  | { type: "event"; event: GameEvent }
  | { type: "error"; message: string }
  | { type: "seat"; seat: string | null; human_seats: string[] }
  | { type: "stops"; full_control: boolean; applied: boolean }
  | { type: "pong" };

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
  size: number;
  seats: TableSeat[];
  game_id: string | null;
  you_are_host: boolean;
  can_start: string | null;
}

export interface Card {
  oracle_id: string;
  name: string;
  mana_cost: string;
  cmc: number;
  type_line: string;
  oracle_text: string;
  color_identity: string[];
  commander_legal: string;
  image: string;
  image_small: string;
}

export interface DeckCard {
  name: string;
  count: number;
  // Chosen printing (Moxfield-style); absent = default art.
  set_code?: string;
  collector_number?: string;
  image?: string;
  image_small?: string;
}

export interface Printing {
  set: string;
  collector_number: string;
  set_name: string;
  released_at: string;
  image: string;
  image_small: string;
  promo: boolean;
  digital: boolean;
  full_art: boolean;
  frame_effects: string[];
  border_color: string;
  finishes: string[];
  artist: string;
}

export interface DeckSummary {
  deck_id: string;
  name: string;
  card_count: number;
  commanders: string[];
  colors?: string;
  bracket?: number;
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

export interface BracketEstimate {
  bracket: number;
  label: string;
  game_changers: string[];
  mass_land_denial: string[];
  extra_turns: string[];
  tutors: string[];
  reasons: string[];
}

export interface DeckValidation {
  ok: boolean;
  card_count: number;
  unresolved: string[];
  off_identity: string[];
  banned?: string[];
  duplicates?: string[];
  unsupported?: string[];
  color_identity: string[];
  warnings: string[];
  bracket?: BracketEstimate;
}

/** A generated AI opponent deck (registry summary). */
export interface AIDeckSummary {
  deck_id: string;
  name: string;
  commander: string;
  bracket: number;
  archetype: string;
  colors: string;
  created: number;
  estimate?: BracketEstimate;
}

/** A bundled precon (playable by either seat). */
export interface Precon {
  precon_id: string;
  name: string;
  commander: string | null;
  commander_inferred?: boolean;
  strategy: string;
  colors: string;
  card_count: number;
}



export interface Deck extends DeckSummary {
  mainboard: DeckCard[];
  validation?: DeckValidation;
}

// A card as seen in board.state (bridge shape; partial).
/** A commander for the command zone: the card, where it is, what casting it costs now. */
export interface CommanderCard extends BoardCard {
  /** "command" while it sits in the zone; else where the card is (battlefield, graveyard, exile, hand, library, stack). */
  zone?: string;
  /** Casts from the command zone so far; the tax is {2} per cast. */
  cast_count?: number;
  tax?: number;
  /** Combat damage this commander has dealt to each player, by name (21 is lethal). */
  damage_dealt?: Record<string, number>;
}

export interface BoardCard {
  id?: string;
  name: string;
  mana_cost?: string;
  tapped?: boolean;
  rules?: string[];
  playable?: boolean;
  power?: string;
  toughness?: string;
  loyalty?: number;
  counters?: Record<string, number>;
  summoning_sick?: boolean;
  token?: boolean;
  face_down?: boolean;
  copy?: boolean;
  original_card?: string;
  /** Engine says current rules differ from the printed card. */
  modified?: boolean;
  /** Owner's name, only when someone else controls it (stolen permanents). */
  owner?: string;
  /** Host permanent's id, for equipment/auras on the battlefield. */
  attached_to?: string;
  /** Ids of equipment/auras attached to this permanent. */
  attachments?: string[];
  /** First 3 chars of the engine UUID — what log lines embed ("Name [58c]"). */
  uid?: string;
  /** Current card types from the engine ("Artifact", "Creature", …) — not
   *  printed: an animated land is a creature here. Absent in older replays. */
  types?: string[];
}

export interface BoardPlayer {
  name: string;
  life: number;
  is_you?: boolean;
  is_active?: boolean;
  library_size?: number;
  hand_size?: number;
  hand?: BoardCard[];
  battlefield?: BoardCard[];
  graveyard?: BoardCard[];
  exile?: BoardCard[];
  /** The command zone: each commander as a card (engine ≥ pin/2026-09-17b), or a bare name in older records. */
  commanders?: (string | CommanderCard)[];
  /** Player-level counters: experience, poison, energy (bridge: player.getCounters). */
  counters?: Record<string, number>;
  /** Floating mana by symbol (W U B R G C), present only while non-empty. */
  mana_pool?: Record<string, number>;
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

// ---- owner health (server: health.py, docs/app-health.md) ----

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
    pool?: {
      observers: number;
      bridges: number;
      ai_bridges: number;
      size: number;
      ai_size: number;
      spawning: number;
      last_spawn: number | null;
      cold_spawns: number;
      last_cold_spawn: number | null;
      spawn_failures: number;
      ready: boolean;
    } | null;
  };
  pool_starved: boolean;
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

export interface AccessToken {
  id: string;
  label: string;
  created: number;
  last_used: number | null;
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
