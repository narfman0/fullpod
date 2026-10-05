import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { Deckbuilder, type DeckSource, withArtFrom } from "./Deckbuilder";
import { quietApi } from "./test/api";
import type { Deck, PreconDeck } from "./types";

vi.mock("./api");

const LIST = {
  card_count: 3,
  commanders: [{ name: "Atraxa, Praetors' Voice", count: 1 }],
  considering: [],
  gameplan: "",
  gameplan_hash: "",
  list_hash: "",
  mainboard: [
    { name: "Sol Ring", count: 1 },
    { name: "Forest", count: 2 },
  ],
  source: {},
  token_art: {},
  user_id: null,
  validation: { bracket: null, warnings: [], unsupported: [], unresolved: [] },
};
const PRECON = { ...LIST, deck_id: "pc-1", name: "Corrupting Influence", strategy: "Poison and proliferate" } as unknown as PreconDeck;
const MINE = { ...LIST, deck_id: "d-1", name: "My deck", user_id: "u-1" } as unknown as Deck;

function open(source: DeckSource) {
  return render(<Deckbuilder source={source} onClose={() => {}} onPlay={() => {}} onClone={() => {}} />);
}

beforeEach(() => {
  quietApi(api);
  vi.mocked(api.getPrecon).mockResolvedValue(PRECON);
  vi.mocked(api.getDeck).mockResolvedValue(MINE);
  vi.mocked(api.getCardByName).mockRejectedValue(new Error("not in this test"));
  // The list view is the one with steppers and printing badges on every line.
  localStorage.setItem("fullpod.deckView", "list");
});

// docs/decks.md "Opening a deck read-only": a deck that isn't yours is a view.
describe("Deckbuilder read-only view", () => {
  it("gives a precon no search, no editing controls and no Save, and offers Clone and Play", async () => {
    open({ kind: "precon", precon_id: "pc-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(screen.getByText("Corrupting Influence")).toBeInTheDocument();

    expect(screen.queryByLabelText("Search cards")).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue("Corrupting Influence")).not.toBeInTheDocument(); // the name is text, not a field
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save & Play/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit as text/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Strengthen/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "−" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "art" })).not.toBeInTheDocument();

    expect(screen.getByRole("button", { name: "Clone" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play" })).toBeEnabled();
  });

  it("is the editor for a deck of yours (so the test above is about the gate)", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(screen.getByLabelText("Search cards")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "−" }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Clone" })).not.toBeInTheDocument();
  });
});

// The printing picker's merge: a line that names no printing keeps the one
// chosen on the line it replaces (a bulk edit, a legendary made commander).
describe("withArtFrom", () => {
  const chosen = { name: "Sol Ring", count: 1, set_code: "LEA", collector_number: "270", image: "big.jpg", image_small: "small.jpg" };

  it("carries the previous line's printing onto a line that names none", () => {
    expect(withArtFrom({ name: "Sol Ring", count: 2 }, chosen)).toEqual({ ...chosen, count: 2 });
  });

  it("keeps a printing the new line names", () => {
    const line = { name: "Sol Ring", count: 1, set_code: "C21", collector_number: "263" };
    expect(withArtFrom(line, chosen)).toBe(line);
  });

  it("leaves the line alone when there is nothing to carry", () => {
    const line = { name: "Sol Ring", count: 1 };
    expect(withArtFrom(line, undefined)).toBe(line);
    expect(withArtFrom(line, { name: "Sol Ring", count: 1 })).toBe(line);
  });
});

// docs/credits.md "How often": a refusal from Generate is the server's
// sentence, not "Error: 429: {…}".
describe("Deckbuilder gameplan", () => {
  it("shows the server's sentence when Generate is refused", async () => {
    const sentence = "That's a lot of generated gameplans in an hour — try again in a little while, or write this one yourself";
    vi.mocked(api.generateGameplan).mockRejectedValue(new Error(`429: ${JSON.stringify({ detail: sentence })}`));
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Gameplan/ }));
    fireEvent.click(screen.getByRole("button", { name: /Generate/ }));
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });
});
