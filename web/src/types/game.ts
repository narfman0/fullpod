// The game websocket: events, decisions, the stack, server messages.
// Server is the source of truth (bridge_protocol.py, docs/api.md). The
// event envelope is generated (`make types`); what rides in `data` is the
// engine's and is described here by hand.
import type { BoardPlayer } from "./board";
import type { components } from "./openapi";

export type GameEvent = components["schemas"]["GameEvent"];

// What on the board an option refers to (server: bridge_protocol._choice_ref).
export interface OptionRef {
  card?: string; // engine short id, matches BoardCard.id
  /** Exact card name (abilities: their source card) — the card sheet key for
   *  options whose card isn't on the board (library search, graveyard picks). */
  name?: string;
  player?: string; // player name (targets): the label, for reading
  /** The seat a player option points at ("You", "P2", "AI-1"; server:
   *  `seat_loop.with_seats`) — what the board matches it to, never the label. */
  seat?: string;
  kind: string; // cast | land | activate | attacker | blocker | target | permanent | card | tap_source | mana_source
  /** Card targets only: the zone this card is being picked from — hand,
   *  battlefield, graveyard, exile, command, stack (a spell being countered or
   *  copied), or "hidden" for a card the result shows nowhere, which is a
   *  library search (server: `bridge_protocol._zone_index`). */
  zone?: string;
  /** attacker, at a pod: the defenders this creature may attack when it is
   *  not all of them (goaded, "can't attack you") — ids from `defenders`. */
  defenders?: string[];
  /** blocker: the attackers this creature may block (flying, "can't be
   *  blocked except by…", attacking someone else at a pod) — ids from
   *  `incoming_attackers`; empty with `block_reason` when it can block none
   *  (docs/board-ui.md "Blocking"). Absent from engines before pin/2026-09-23c. */
  can_block?: string[];
  block_reason?: string;
}

export interface DecisionOption {
  id: string;
  label: string;
  detail?: string;
  /** A mana source: what tapping it actually adds ("{G}{G}" for a Forest
   *  under Mana Reflection), the board's replacements applied by the engine.
   *  The rules text in `detail` is what it reads, which is not the same
   *  thing; a payment counts from this. Absent from engines before
   *  pin/2026-09-23d, and from a source whose ability has more than one
   *  answer of its own size. */
  produces?: string;
  ref?: OptionRef;
  /** A mana prompt's floating mana of one colour (the label), with how many
   *  pips float: a chip that joins the selection once per pip spent, never a
   *  button that answers (docs/board-ui.md "Paying with several sources"). */
  pool?: { count: number };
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
  /** blockers: who is attacking; `min_blockers` is menace and its kin ("can't
   *  be blocked except by two or more"), a check of the whole declaration. */
  incoming_attackers?: { id?: string; name?: string; min_blockers?: number }[];
  already_attacking?: string[];
  /** attackers, at a pod: who can be attacked — players (engine usernames),
   *  planeswalkers and battles (board ids) — answered as `atk:p1>P2`
   *  (docs/board-ui.md "Attacking at a pod"). */
  defenders?: { id: string; name: string; kind: string; controller?: string; seat?: string }[];
  /** attackers: everything is attacking and the engine re-asks only to confirm — the `no` option is "Done". */
  confirm?: boolean;
  /** priority: mana was tapped at this window and can be taken back (XMage's UNDO; the socket's `take_back`). */
  can_take_back?: boolean;
  /** target, a several-targets prompt past its first pick: the ids chosen so
   *  far (marked selected on the board), and the engine's label for the button
   *  that keeps them ("Done") — the `no` option (server: DecisionRenderer.chosenSoFar). */
  chosen?: string[];
  done_text?: string;
  /** target, dividing damage (or distributing counters) among targets: the
   *  total, the picks so far by name, and the sentence that says what each
   *  takes and what Done does — the bar reads it in place of the engine's
   *  "selected 1 of 3, min 1" (server: bridge_protocol.divide_prompt;
   *  docs/board-ui.md "Dividing damage"). */
  divide?: { total: number; what: "damage" | "counters"; max_targets: number; chosen: { id: string; name: string }[]; text: string };
  /** target: the one zone a card search picks from, when all its cards share
   *  one — "hidden" is a library search, and the panel draws the rest of your
   *  deck around the legal cards (docs/board-ui.md "The rest of your deck,
   *  dimmed"). Absent when the decision isn't a card search or the cards come
   *  from several zones. */
  search_zone?: string;
  /** choice: a long list (a creature type) gets a filter box; the engine's sub-message. */
  searchable?: boolean;
  sub_message?: string;
  /** Which card is asking (ask / target prompts; server: DecisionRenderer.source):
   *  the engine's second message, with the live card's id when it resolved. */
  source?: { name: string; id?: string };
  /** amount: the bounds for the number input; pile: the two piles' card names. */
  min?: number;
  max?: number;
  pile1?: string[];
  pile2?: string[];
  /** mana: the cost still owed ("{1}{G}") and the spell it is for (server: bridge_protocol.mana_prompt_parts). */
  cost?: string;
  paying_for?: string;
  /** mana: the seat's suggested payment — option ids, a pool colour's once per
   *  pip — which the board opens with selected; Pay answers `pay:` with the
   *  whole selection (docs/board-ui.md "Paying with several sources"). Absent
   *  when the seat has nothing to suggest (an unmodelled pip, nothing clean
   *  covers the cost) and from engines before pin 2026-10-15. */
  suggested?: string[];
  /** multi_amount: one stepper per item, and a total the engine holds you to (server: bridge_protocol.decision_meta). */
  items?: { description: string; min: number; max: number; default: number }[];
  total_min?: number;
  total_max?: number;
  /** Top of stack first (server: bridge_protocol._stack_item). Bare strings
   *  are what older games recorded — render those name-only. */
  stack?: (string | StackItem)[];
  /** A "Pass until…" hold still armed behind this question ("holding for your
   *  turn"): it survives a forced decision, so the panel says so and offers
   *  Stop (server: bridge_protocol.decision_meta; docs/board-ui.md "Hold Pass"). */
  holding?: string;
  /** confirm: what this answer can be remembered by — the question with the
   *  asking card's name as `{this}`, and the asking ability when something
   *  asked it. Present means Yes/No can be held for "always" (server:
   *  bridge_protocol.decision_meta; docs/board-ui.md "Remembered answers"). */
  auto_answer_text?: string;
  original_id?: string;
}

/** One object on the stack (spell or ability), as the priority event records it. */
export interface StackItem {
  id?: string;
  name: string;
  /** What put it there: a spell cast, an ability activated, or a trigger the
   *  game added on its own (engine pin/2026-09-28b; absent on older records).
   *  "Pass until the stack resolves" passes on through new triggers and stops
   *  at a new spell or activation (docs/board-ui.md "Hold Pass"). */
  kind?: "spell" | "activated" | "triggered";
  /** For a triggered/activated ability: the card the ability belongs to. */
  source_card?: string;
  ability_text?: string;
  /** Controller's display name. */
  owner?: string;
  targets?: { id?: string; name: string }[];
  /** The X announced for this spell or ability. */
  x?: number;
}

/** Where a held Pass keeps passing to (server: bridge_protocol.PASS_UNTIL_KINDS). */
export type PassUntilKind = "my_turn" | "prev_end_step" | "stack_resolves";

/** A chat line the server refused (the rate limit, mostly): why, and the text
 *  it refused, so the composer hands it back instead of losing it. */
export type ChatRefusal = { message: string; text: string };

export type ServerMessage =
  | { type: "event"; event: GameEvent }
  /** A seat's board from before the socket's `since`, whole (#76): the base
   *  the deltas after it fold onto. Never an event of the stream. */
  | { type: "board.sync"; seq: number; seat: string | null; board: BoardPlayer[] }
  | { type: "error"; message: string; kind?: string }
  | { type: "seat"; seat: string | null; human_seats: string[]; idle_seat_s?: number; last_seq?: number }
  | { type: "stops"; full_control: boolean; applied: boolean }
  | { type: "pong" };
