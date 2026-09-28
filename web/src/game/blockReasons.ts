// Why the board dims a creature at declare blockers, said once per reason
// rather than once per creature (docs/board-ui.md "Blocking: only the
// blocks the rules allow" — "The bar says why, once"). A landfall board of
// sixty tokens against a flyer dims sixty cards; the dimmed cards are the
// list, the bar's job is the reason.
import type { BoardCard } from "../types";

/** A blocker the seat offered with no legal attacker, and its reason. */
export interface CantBlock {
  card: BoardCard;
  reason: string;
}

/** One line of the bar: every creature sharing one reason. */
export interface CantBlockGroup {
  reason: string;
  cards: BoardCard[];
}

/** Up to this many creatures the bar names; past it, it counts them. */
export const NAMED_LIMIT = 3;

/** Group by reason, in the order the reasons first appear (the seat sends
 *  blockers in board order, so the first line is the first dimmed card's).
 *  Distinct reasons stay distinct lines: "can't block any attacker" beside
 *  the flyer's. */
export function groupCantBlock(list: readonly CantBlock[]): CantBlockGroup[] {
  const groups = new Map<string, CantBlockGroup>();
  for (const { card, reason } of list) {
    let g = groups.get(reason);
    if (!g) groups.set(reason, (g = { reason, cards: [] }));
    g.cards.push(card);
  }
  return [...groups.values()];
}
