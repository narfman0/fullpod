/** Commander bracket labels, shared by everything that shows a bracket.
 *
 *  The lobby's Decks tab and the new-game wizard each kept their own copy of
 *  this table, which is one edit away from two vocabularies for the same
 *  number. `BRACKET_TITLE` is the sentence that says what a bracket *is*: the
 *  number appears in three shapes on the Decks tab (a deck card's estimate, a
 *  group heading, a row disagreeing with its group) and none of them said
 *  where it came from. The deckbuilder keeps its own hover — the per-deck
 *  `reasons` the server's estimate carries, which is more specific than this.
 */
export const BRACKETS: Record<number, string> = { 1: "Exhibition", 2: "Core", 3: "Upgraded", 4: "Optimized", 5: "cEDH" };

export const BRACKET_TITLE = "Commander bracket — a rough power level from 1 (casual) to 5 (competitive), estimated from the list";
