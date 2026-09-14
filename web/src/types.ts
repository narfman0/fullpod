// WS + REST protocol shapes. Server is the source of truth.

export interface GameEvent {
  seq: number;
  ts: number;
  type: string;
  seat?: string;
  data: Record<string, unknown>;
}

export interface DecisionOption {
  id: string;
  label: string;
  detail?: string;
}

export interface DecisionRequest {
  request_id: string;
  message: string;
  options: DecisionOption[];
}

export type ServerMessage = { type: "event"; event: GameEvent } | { type: "error"; message: string };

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
}

export interface DeckSummary {
  deck_id: string;
  name: string;
  card_count: number;
  commanders: string[];
}

export interface DeckValidation {
  ok: boolean;
  card_count: number;
  unresolved: string[];
  off_identity: string[];
  color_identity: string[];
  warnings: string[];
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
}
