// What a search prompt doesn't offer: the rest of your deck, inferred.
//
// A search of a hidden zone (`search_zone: "hidden"`, the server's name for
// "these cards are in no zone the board shows" — a library, in practice)
// offers only the legal cards (docs/engine.md "A typed library search only
// offers what's legal"), and nothing hands the client what else is down
// there. This works it out: the deck's mainboard, minus every card of yours
// the board can already see, minus what is on the stack, minus the cards the
// prompt itself is offering. A pure function on plain data — the one thing
// here that could be silently wrong, so it is kept where it can be read and
// checked on its own (docs/board-ui.md "The rest of your deck, dimmed").
//
// It refuses rather than guesses: `null` whenever the subtraction doesn't add
// up (an offered card the deck can't account for — a search of someone else's
// library or hand — or a face-down card of yours whose name nobody knows).
// A wrong list is worse than no list.
import type { BoardCard, BoardPlayer, CommanderCard, DecisionOption, StackItem } from "../types";

/** A deck line: `Deck.mainboard` (name + how many). */
export interface DeckLine {
  name: string;
  count: number;
}

/** One card of the remainder, with how many copies are still unaccounted for. */
export interface RestCard {
  name: string;
  count: number;
}

export function restOfDeck({
  mainboard,
  board,
  stack,
  options,
}: {
  mainboard: DeckLine[];
  board: BoardPlayer[] | null;
  stack: StackItem[];
  options: DecisionOption[];
}): RestCard[] | null {
  const you = (board ?? []).find((p) => p.is_you);
  if (!you || !mainboard.length) return null;
  const rest = new Map<string, number>();
  for (const line of mainboard) rest.set(line.name, (rest.get(line.name) ?? 0) + line.count);
  /** Account for one copy. False when the deck has none left to account for —
   *  which is only news for the cards the prompt offers (see below). */
  const take = (name: string): boolean => {
    const n = rest.get(name) ?? 0;
    if (n <= 0) return false;
    if (n === 1) rest.delete(name);
    else rest.set(name, n - 1);
    return true;
  };

  // Everything of yours the board shows, wherever it is: your own zones, and
  // your cards under someone else's control (`owner` names you). Each card
  // once — a commander on the battlefield is listed both as a permanent and
  // in the command zone. Tokens were never in the deck; a card the mainboard
  // doesn't list (your commander, a card stolen from an opponent) is simply
  // not one of the copies being counted.
  // A board card doesn't always wear the name its deck line does, and the
  // count is of physical cards: a copy (Clone, Phantasmal Image) is named
  // after what it copies, with the card itself in `original_card`; a
  // transformed double-faced card is named after its back face (Ormendahl,
  // in a precon), with the front — the deck's line — in `original_card`.
  // Engine: `Views.permanentInfo` sends `name` as the display name and
  // `original_card` as `CardView.alternateName`, which is the copied-from
  // card for a copy and the other face for a transformable permanent. An
  // untransformed double-face is the common case and its `name` is already
  // the deck's line, so the other face is only tried when the name isn't a
  // copy this deck can still account for.
  // A face-down card of yours is named by the card it is (`printed_name`, #83).
  const physicalName = (c: BoardCard): string => {
    if (c.printed_name) return c.printed_name;
    if (c.copy) return c.original_card ?? c.name;
    if (c.original_card && !rest.has(c.name)) return c.original_card;
    return c.name;
  };

  const seen = new Set<string>();
  for (const p of board ?? []) {
    const commanders = (p.commanders ?? []).filter((c): c is CommanderCard => typeof c !== "string");
    const cards: BoardCard[] = [...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? []), ...commanders];
    for (const c of cards) {
      if (!(p.is_you ? !c.owner : c.owner === you.name)) continue;
      if (c.token) continue;
      if (c.face_down && !c.printed_name) return null; // a card of yours nobody can name: every count below it is a guess
      if (c.id) {
        if (seen.has(c.id)) continue;
        seen.add(c.id);
      }
      take(physicalName(c));
    }
  }
  // Spells on the stack are out of the library too — the tutor being resolved
  // is usually one of them. An ability (`source_card`) is not a card leaving
  // a zone; its card is already counted where it sits.
  for (const item of stack) if (!item.source_card && (!item.owner || item.owner === you.name)) take(item.name);
  // The prompt's own cards are the legal ones, shown as buttons. Every one of
  // them must be a copy this deck still has down there; when one isn't, these
  // cards are not from this deck's library (someone else's library or hand)
  // and the remainder would be a list of the wrong cards.
  for (const o of options) {
    const name = o.ref?.name;
    if (name && !take(name)) return null;
  }
  return [...rest]
    .filter(([, count]) => count > 0)
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => a.name.localeCompare(b.name));
}
