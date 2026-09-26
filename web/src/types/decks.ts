// Cards, decks, printings, validation, the AI registry and precons — all
// generated from the server's response shapes (`make types`, openapi.d.ts).
import type { components } from "./openapi";

type S = components["schemas"];

export type Card = S["Card"];
export type DeckCard = S["DeckCard"];
export type Printing = S["Printing"];
export type DeckSummary = S["DeckSummary"];
export type BracketEstimate = S["BracketEstimate"];
export type DeckValidation = S["DeckValidation"];
export type Deck = S["Deck"];
/** Where a deck's list is maintained when it isn't here (`docs/decks.md "Moxfield sync"`).
 *  Not `Deckbuilder.DeckSource`, which is what the builder has open. */
export type DeckOrigin = S["DeckOrigin"];
/** What a sync answers with: the deck as it now stands, plus the cards in and out. */
export type DeckSync = S["DeckSync"];
export type DeckDiff = S["DeckDiff"];
export type ParsedDeck = S["ParsedDeck"];
/** The `POST /api/decks` body: a pasted list, or the builder's structured deck. */
export type DeckSave = S["DeckSave"];
/** `POST /api/decks/{id}/gameplan`: the deck with the model's plan written onto
 *  it, `cached` when its list already had one (`docs/decks.md` "Gameplan"). */
export type DeckGameplan = S["DeckGameplan"];
/** An LLM pass over one of your decks (`docs/deck-strengthen.md`): advice —
 *  an assessment and validated swaps you apply one at a time — never a deck. */
export type Strengthen = S["Strengthen"];
export type StrengthenSwap = S["StrengthenSwap"];
export type AIDeckSummary = S["AIDeckSummary"];
export type AIDeckRecord = S["AIDeckRecord"];
export type Precon = S["Precon"];
/** One precon in the deck shape: what the deckbuilder opens read-only. */
export type PreconDeck = S["PreconDeck"];

// Token art (docs/decks.md "Token art")
export type TokenPrint = S["TokenPrint"];
export type TokenArtChoice = S["TokenArtChoice"];
export type TokenArt = S["TokenArt"];
export type TokenArtOverrides = S["TokenArtOverrides"];
