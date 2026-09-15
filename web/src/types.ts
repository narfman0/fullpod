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
export type DecisionKind = "priority" | "attackers" | "blockers" | "target" | "mana" | "confirm" | "amount" | "pile" | "choice";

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
  stack?: string[];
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
  commanders?: (string | { name: string })[];
}

export interface Features {
  /** LLM opponents usable by this account (server switch AND plan). */
  llm: boolean;
  /** The server has LLM opponents but this account's plan doesn't: show the option grayed out. */
  llmLocked?: boolean;
  auth?: boolean;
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
  client_id: string;
  auth: boolean;
  budget: null | { daily_usd: number | null; monthly_usd: number | null; today_usd: number; month_usd: number };
  plan: "free" | "pro" | "owner";
  llm_allowed: boolean;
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

export interface ServerStatus {
  features: Features;
  engine: "ready" | "warming" | "down" | "off";
  games_running: number;
  mode: string;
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
