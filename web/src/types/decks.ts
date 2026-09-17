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
export type ParsedDeck = S["ParsedDeck"];
export type AIDeckSummary = S["AIDeckSummary"];
export type AIDeckRecord = S["AIDeckRecord"];
export type Precon = S["Precon"];
