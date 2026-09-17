// Cards, decks, printings, validation, the AI registry and precons.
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
