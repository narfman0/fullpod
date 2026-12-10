/// <reference types="vite/client" />
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { Deckbuilder, type DeckSource, withArtFrom } from "./Deckbuilder";
import deckbuilderCss from "./deckbuilder.css?raw";
import { quietApi } from "./test/api";
import type { Card, Deck, PreconDeck, Printing } from "./types";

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

function open(source: DeckSource, llm = true) {
  return render(<Deckbuilder source={source} onClose={() => {}} onPlay={() => {}} onClone={() => {}} llm={llm} />);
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
    expect(screen.getByRole("button", { name: /Strengthen/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Gameplan/ })).toBeInTheDocument();
  });

  it("draws no Gameplan tab and no Strengthen for an account LLM features are hidden from", async () => {
    open({ kind: "deck", deck_id: "d-1" }, false);
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Strengthen/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Gameplan/ })).not.toBeInTheDocument();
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

// The command zone is one of the 100: a card made commander leaves the
// mainboard, and one removed as commander goes back in. Promoting used to
// copy the line, so the deck read 101 with the commander twice (2026-10-14).
describe("Deckbuilder make commander", () => {
  const LEGEND = "Derevi, Empyrial Tactician";
  // A tile's accessible name is the card's name, then its tags and set badge.
  const tiles = (name: string) => screen.getAllByRole("button", { name: (n) => n.startsWith(name) });
  const card = (name: string, type_line: string) =>
    ({ name, type_line, oracle_id: name, mana_cost: "", oracle_text: "", image: "", image_small: "", keywords: [], color_identity: [], cmc: 0, commander_legal: "legal", edhrec_rank: null, game_changer: false, set_code: "" }) as unknown as Card;
  const deck = {
    ...MINE,
    card_count: 3,
    mainboard: [
      { name: "Sol Ring", count: 1 },
      { name: LEGEND, count: 1, set_code: "C13", collector_number: "186", tags: ["cmd"] },
    ],
  } as unknown as Deck;

  beforeEach(() => {
    vi.mocked(api.getDeck).mockResolvedValue(deck);
    vi.mocked(api.getCardByName).mockImplementation(async (name) =>
      card(name, name === LEGEND || name === "Atraxa, Praetors' Voice" ? "Legendary Creature" : "Artifact"),
    );
    localStorage.setItem("fullpod.deckView", "cards");
  });

  it("moves the card out of the mainboard and the old commander back in, and demotion returns it", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("3 cards")).toBeInTheDocument();
    fireEvent.click(tiles(LEGEND)[0]);
    fireEvent.click(await screen.findByRole("button", { name: "★ Make commander" }));

    // Still 100 (well, 3): one Derevi, in the summary strip; Atraxa back among the creatures.
    expect(screen.getByText("3 cards")).toBeInTheDocument();
    expect(tiles(LEGEND)).toHaveLength(1);
    expect(tiles("Atraxa, Praetors' Voice")).toHaveLength(1);
    fireEvent.click(tiles(LEGEND)[0]);
    expect(screen.getByRole("button", { name: "Remove as commander" })).toBeInTheDocument();
    // The line kept its printing: the sheet's art button names it.
    expect(screen.getByRole("button", { name: "Art: C13 186" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove as commander" }));

    expect(screen.getByText("3 cards")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Commander" })).not.toBeInTheDocument();
    expect(tiles(LEGEND)).toHaveLength(1);
    fireEvent.click(tiles(LEGEND)[0]);
    expect(screen.getByRole("button", { name: "★ Make commander" })).toBeInTheDocument();
  });
});

// docs/decks.md "Deckbuilder UI": unsaved work shows on Save, and leaving
// asks first — "← Decks" used to drop edits without a word.
describe("Deckbuilder unsaved work", () => {
  const openMine = (onClose: () => void) =>
    render(<Deckbuilder source={{ kind: "deck", deck_id: "d-1" }} onClose={onClose} onPlay={() => {}} onClone={() => {}} />);

  it("makes Save the primary action once the list changes", async () => {
    openMine(() => {});
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).not.toHaveClass("primary");
    fireEvent.click(screen.getAllByRole("button", { name: "+" })[0]);
    expect(screen.getByRole("button", { name: "Save" })).toHaveClass("primary");
  });

  it("leaves at once with nothing unsaved", async () => {
    const onClose = vi.fn();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    openMine(onClose);
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← Decks" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
  });

  it("asks before leaving with unsaved changes, and stays on Cancel", async () => {
    const onClose = vi.fn();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    openMine(onClose);
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "+" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "← Decks" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/^Leave without saving\?/));
    expect(onClose).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "← Decks" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
  });

  // Save stores the printing, so choosing one (or going back to the
  // default art) is an edit like a count — it used to slip past the check.
  const PRINTING = { set: "C21", collector_number: "263", set_name: "Commander 2021", released_at: "2021-04-23", image: "", image_small: "", artist: "", digital: false, full_art: false } as unknown as Printing;
  const withInfo = () => {
    vi.mocked(api.getCardByName).mockImplementation(async (name) => ({ name, type_line: "Artifact", oracle_id: name, cmc: 1, color_identity: [] }) as unknown as Card);
    vi.mocked(api.getPrintings).mockResolvedValue([PRINTING]);
  };

  it("counts choosing a printing as unsaved, and leaving asks", async () => {
    withInfo();
    const onClose = vi.fn();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    openMine(onClose);
    await screen.findByText("Sol Ring"); // re-rendered when the card info lands
    // The picker opens once the card's info is in.
    await vi.waitFor(() => {
      fireEvent.click(screen.getAllByRole("button", { name: "art" })[0]);
      expect(screen.getByRole("button", { name: "Default art" })).toBeInTheDocument();
    });
    fireEvent.click(await screen.findByTitle(/^Commander 2021/));
    expect(screen.getByRole("button", { name: "C21 263" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toHaveClass("primary");
    fireEvent.click(screen.getByRole("button", { name: "← Decks" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/^Leave without saving\?/));
    expect(onClose).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("counts going back to the default art as unsaved", async () => {
    withInfo();
    vi.mocked(api.getDeck).mockResolvedValue({ ...MINE, mainboard: [{ name: "Sol Ring", count: 1, set_code: "C21", collector_number: "263" }, { name: "Forest", count: 2 }] } as unknown as Deck);
    openMine(() => {});
    await screen.findByText("Sol Ring"); // re-rendered when the card info lands
    await vi.waitFor(() => {
      fireEvent.click(screen.getByRole("button", { name: "C21 263" }));
      expect(screen.getByRole("button", { name: "Default art" })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: "Default art" }));
    expect(screen.queryByRole("button", { name: "C21 263" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toHaveClass("primary");
  });

  it("asks the browser before the tab closes while changes are unsaved", async () => {
    openMine(() => {});
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    const clean = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);

    fireEvent.click(screen.getAllByRole("button", { name: "+" })[0]);
    const dirty = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
  });
});

// docs/decks.md "Deckbuilder UI": a search hit says whether the card is
// already in the deck (singleton) and dims when it is outside the
// commander's colour identity — before it is added, not after.
describe("Deckbuilder search hits", () => {
  const card = (name: string, color_identity: string[]) =>
    ({ name, type_line: "Artifact", oracle_id: name, mana_cost: "", oracle_text: "", image: "", image_small: "", keywords: [], color_identity, cmc: 0, commander_legal: "legal", edhrec_rank: null, game_changer: false, set_code: "" }) as unknown as Card;
  const IDENTITY: Record<string, string[]> = { "Atraxa, Praetors' Voice": ["W", "U", "B", "G"], "Sol Ring": [], Forest: ["G"] };

  beforeEach(() => {
    vi.mocked(api.getCardByName).mockImplementation(async (name) => card(name, IDENTITY[name] ?? []));
    vi.mocked(api.searchCards).mockResolvedValue([card("Sol Ring", []), card("Lightning Bolt", ["R"]), card("Atraxa, Praetors' Voice", ["W", "U", "B", "G"])]);
  });

  const search = async (text: string) => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("4 cards")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search cards"), { target: { value: text } });
    return screen.findAllByRole("option");
  };

  it("badges a hit already on a board and leaves a new one bare", async () => {
    const [sol, bolt, atraxa] = await search("ring");
    expect(sol).toHaveTextContent("in deck");
    expect(atraxa).toHaveTextContent("commander");
    expect(bolt).not.toHaveTextContent(/in deck|commander|considering/);
  });

  it("dims a hit outside the commander's colour identity, and only that one", async () => {
    const hits = await search("ring");
    // The commander's card info arrives after the list renders.
    await vi.waitFor(() => expect(hits[1]).toHaveClass("off-color"));
    expect(hits[1]).toHaveAttribute("title", "outside the commander's colors");
    expect(hits[0]).not.toHaveClass("off-color");
    expect(hits[2]).not.toHaveClass("off-color");
  });
});

// docs/decks.md "Deckbuilder UI": validation warnings open as a list (a hover
// title is invisible on a phone), and a card outside the commander's colour
// identity is badged like an unknown or unsupported one.
describe("Deckbuilder warnings and colour identity", () => {
  const card = (name: string, color_identity: string[]) =>
    ({ name, type_line: "Instant", oracle_id: name, mana_cost: "", oracle_text: "", image: "", image_small: "", keywords: [], color_identity, cmc: 1, commander_legal: "legal", edhrec_rank: null, game_changer: false, set_code: "" }) as unknown as Card;
  const COLORS: Record<string, string[]> = { "Atraxa, Praetors' Voice": ["W", "U", "B", "G"], "Sol Ring": [], Forest: ["G"], "Lightning Bolt": ["R"] };
  const deck = {
    ...MINE,
    mainboard: [...MINE.mainboard, { name: "Lightning Bolt", count: 1 }],
    validation: { bracket: null, warnings: ["Lightning Bolt is outside the commander's colors", "Deck has 4 cards, needs 100"], unsupported: [], unresolved: [] },
  } as unknown as Deck;

  beforeEach(() => {
    vi.mocked(api.getDeck).mockResolvedValue(deck);
    vi.mocked(api.getCardByName).mockImplementation(async (name) => card(name, COLORS[name] ?? []));
  });

  it("opens the warnings as a list from the summary strip's button, and Escape closes it", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    const button = await screen.findByRole("button", { name: "⚠ 2 issues" });
    expect(screen.queryByText("Deck has 4 cards, needs 100")).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(screen.getByText("Deck has 4 cards, needs 100")).toBeInTheDocument();
    expect(screen.getByText("Lightning Bolt is outside the commander's colors")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText("Deck has 4 cards, needs 100")).not.toBeInTheDocument();
    fireEvent.click(button);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByText("Deck has 4 cards, needs 100")).not.toBeInTheDocument();
  });

  it("badges a mainboard card outside the commander's colors in the list and card views", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByTitle("Outside the commander's colors")).toBeInTheDocument();
    // Only the Bolt: Sol Ring is colourless and Forest is green.
    expect(screen.getAllByTitle("Outside the commander's colors")).toHaveLength(1);
    expect(screen.getByTitle("Outside the commander's colors").closest(".line-name")).toHaveTextContent("Lightning Bolt");

    fireEvent.click(screen.getByRole("button", { name: "Cards" }));
    expect(screen.getByText("⚠ off-color").closest(".card-tile")).toHaveAttribute("title", "Lightning Bolt");
  });
});

// docs/decks.md "Deckbuilder UI": a removal can be taken back for a few
// seconds — the line returns with its count, printing and tags, on its board.
describe("Deckbuilder undo a removal", () => {
  const tiles = (name: string) => screen.queryAllByRole("button", { name: (n) => n.startsWith(name) });
  const deck = {
    ...MINE,
    card_count: 4,
    mainboard: [
      { name: "Sol Ring", count: 1, set_code: "C21", collector_number: "263", tags: ["ramp"] },
      { name: "Forest", count: 2 },
    ],
    considering: [{ name: "Mana Crypt", count: 1 }],
  } as unknown as Deck;

  beforeEach(() => {
    vi.mocked(api.getDeck).mockResolvedValue(deck);
    localStorage.setItem("fullpod.deckView", "cards");
  });

  it("puts a line removed from the sheet back with its printing and tags", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("4 cards")).toBeInTheDocument();
    fireEvent.click(tiles("Sol Ring")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Remove from deck" }));

    expect(tiles("Sol Ring")).toHaveLength(0);
    expect(screen.getByText("Removed Sol Ring")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));

    expect(screen.queryByText("Removed Sol Ring")).not.toBeInTheDocument();
    expect(screen.getByText("4 cards")).toBeInTheDocument();
    fireEvent.click(tiles("Sol Ring")[0]);
    expect(screen.getByRole("button", { name: "Art: C21 263" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove tag ramp" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "⇄ Considering" })).toBeInTheDocument(); // back on the deck
  });

  it("keeps only the latest removal: a second one replaces the first", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("4 cards")).toBeInTheDocument();
    fireEvent.click(tiles("Sol Ring")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Remove from deck" }));
    fireEvent.click(tiles("Forest")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Remove from deck" }));

    expect(screen.queryByText("Removed Sol Ring")).not.toBeInTheDocument();
    expect(screen.getByText("Removed Forest")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("3 cards")).toBeInTheDocument(); // both Forests, no Sol Ring
    expect(tiles("Forest")).toHaveLength(1);
    expect(tiles("Sol Ring")).toHaveLength(0);
  });

  it("covers a stepper taking a Considering line to zero, and returns it to Considering", async () => {
    localStorage.setItem("fullpod.deckView", "list");
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Mana Crypt")).toBeInTheDocument();
    const minus = screen.getAllByRole("button", { name: "−" });
    fireEvent.click(minus[minus.length - 1]); // Considering is the last group
    expect(screen.queryByText("Mana Crypt")).not.toBeInTheDocument();
    expect(screen.getByText("Removed Mana Crypt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByRole("heading", { name: /^Considering/ })).toBeInTheDocument();
    expect(screen.getByText("Mana Crypt")).toBeInTheDocument();
  });

  it("leaves out the copy a removed card took when it became the commander meanwhile", async () => {
    const LEGEND = "Derevi, Empyrial Tactician";
    const legend = (name: string) =>
      ({ name, type_line: "Legendary Creature", oracle_id: name, mana_cost: "", oracle_text: "", image: "", image_small: "", keywords: [], color_identity: [], cmc: 3, commander_legal: "legal", edhrec_rank: null, game_changer: false, set_code: "" }) as unknown as Card;
    vi.mocked(api.getDeck).mockResolvedValue({ ...deck, mainboard: [...deck.mainboard, { name: LEGEND, count: 1 }] } as unknown as Deck);
    vi.mocked(api.searchCards).mockResolvedValue([legend(LEGEND)]);
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("5 cards")).toBeInTheDocument();
    fireEvent.click(tiles(LEGEND)[0]);
    fireEvent.click(screen.getByRole("button", { name: "Remove from deck" }));
    expect(screen.getByText("4 cards")).toBeInTheDocument();

    // Derevi, from search, becomes the commander; Atraxa goes back into the deck.
    fireEvent.change(screen.getByLabelText("Search cards"), { target: { value: "dere" } });
    const [hit] = await screen.findAllByRole("option");
    fireEvent.click(within(hit).getByRole("button", { name: "★" }));
    expect(screen.getByText("5 cards")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("5 cards")).toBeInTheDocument(); // not 6: Derevi is in the command zone only
    expect(tiles(LEGEND)).toHaveLength(1);
  });

  it("does not offer Undo for a commander moved back into the deck", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("4 cards")).toBeInTheDocument();
    fireEvent.click(tiles("Atraxa, Praetors' Voice")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Remove as commander" }));
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });
});

// docs/decks.md "Deckbuilder UI": the list view is built for a singleton
// deck — mana-value order, steppers where a count changes, the printing by
// the name.
describe("Deckbuilder list view", () => {
  const info: Record<string, [string, number]> = {
    "Zebra Cub": ["Creature — Cat", 1],
    "Middle Thing": ["Creature — Horror", 3],
    "Alpha Beast": ["Creature — Beast", 5],
    "Llanowar Elves": ["Creature — Elf Druid", 1],
    "Sol Ring": ["Artifact", 1],
    "Mind Stone": ["Artifact", 2],
    Forest: ["Basic Land — Forest", 0],
    "Atraxa, Praetors' Voice": ["Legendary Creature — Phyrexian Angel Horror", 4],
  };
  const deck = {
    ...MINE,
    card_count: 9,
    mainboard: [
      { name: "Alpha Beast", count: 1 },
      { name: "Llanowar Elves", count: 1 },
      { name: "Middle Thing", count: 1 },
      { name: "Zebra Cub", count: 1 },
      { name: "Mind Stone", count: 2 },
      { name: "Sol Ring", count: 1 },
      { name: "Forest", count: 1 },
    ],
  } as unknown as Deck;
  const group = (heading: RegExp) => screen.getByRole("heading", { name: heading }).closest(".type-group") as HTMLElement;
  const names = (heading: RegExp) => [...group(heading).querySelectorAll(".line-name")].map((n) => n.textContent);
  const row = (name: string) => screen.getByText(name).closest(".deck-line") as HTMLElement;

  beforeEach(() => {
    vi.mocked(api.getDeck).mockResolvedValue(deck);
    vi.mocked(api.getCardByName).mockImplementation(async (name) => {
      const [type_line, cmc] = info[name];
      return { name, type_line, cmc, oracle_id: name, mana_cost: "", oracle_text: "", image: "", image_small: "", color_identity: [] } as unknown as Card;
    });
  });

  it("orders a group by mana value, then name, and by name with the toggle — remembered", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByRole("heading", { name: /^Creature/ })).toBeInTheDocument();
    expect(names(/^Creature/)).toEqual(["Llanowar Elves", "Zebra Cub", "Middle Thing", "Alpha Beast"]);
    expect(names(/^Artifact/)).toEqual(["Sol Ring", "Mind Stone"]);

    fireEvent.click(screen.getByRole("button", { name: "name" }));
    expect(names(/^Creature/)).toEqual(["Alpha Beast", "Llanowar Elves", "Middle Thing", "Zebra Cub"]);
    expect(localStorage.getItem("fullpod.deckSort")).toBe("name");
  });

  it("quiets the stepper on a singleton nonbasic, not on a basic land or a line of several", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByRole("heading", { name: /^Creature/ })).toBeInTheDocument();
    expect(row("Sol Ring")).toHaveClass("quiet");
    expect(row("Forest")).not.toHaveClass("quiet");
    expect(row("Mind Stone")).not.toHaveClass("quiet");
    // Quiet is a look, not an absence: the control is still there for a keyboard.
    expect(row("Sol Ring").querySelectorAll("button.step")).toHaveLength(2);
  });

  // The commander has no list line: its tile is in the summary strip.
  it("puts the printing badge right after the name, at the row's end", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByRole("heading", { name: /^Creature/ })).toBeInTheDocument();
    const line = row("Sol Ring");
    const badge = line.querySelector(".printing-badge");
    expect(line.querySelector(".line-name")?.nextElementSibling).toBe(badge);
    expect(line.lastElementChild).toBe(badge);
  });
});

// docs/decks.md "Deckbuilder UI": a summary strip under the header holds the
// commander's one tile and the deck's numbers; on a phone the toolbar links
// fold into a ⋯ menu.
describe("Deckbuilder summary strip", () => {
  const strip = () => screen.getByRole("region", { name: "Deck summary" });
  const thumb = () => within(strip()).getByRole("button", { name: (n) => n.startsWith("Atraxa, Praetors' Voice") });
  const HINT = "No commander — tap ★ on a legendary creature";

  it("holds the commander's tile, its name and the count, and there is no Commander group", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(within(strip()).getByText("4 cards")).toBeInTheDocument();
    expect(strip().querySelector(".sum-name")).toHaveTextContent("Atraxa, Praetors' Voice");
    expect(thumb()).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Commander" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cards" }));
    expect(screen.queryByRole("heading", { name: "Commander" })).not.toBeInTheDocument();
  });

  it("opens the commander's sheet from the strip, and Remove as commander leaves the hint", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    fireEvent.click(thumb());
    fireEvent.click(screen.getByRole("button", { name: "Remove as commander" }));
    expect(within(strip()).getByText(HINT)).toHaveClass("muted");
    expect(within(strip()).getByText("4 cards")).toBeInTheDocument();
  });

  it("says so in muted text when there is no commander", async () => {
    vi.mocked(api.getDeck).mockResolvedValue({ ...MINE, commanders: [] } as unknown as Deck);
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(within(strip()).getByText(HINT)).toHaveClass("muted");
  });

  it("keeps the toolbar a row on a desktop", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Edit as text/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "More deck actions" })).not.toBeInTheDocument();
  });

  it("folds the toolbar links into the ⋯ menu on a phone", async () => {
    const spy = vi.spyOn(window, "matchMedia").mockImplementation(
      (query: string) =>
        ({ matches: query === "(max-width: 760px)", media: query, addEventListener: () => {}, removeEventListener: () => {} }) as unknown as MediaQueryList,
    );
    try {
      open({ kind: "deck", deck_id: "d-1" });
      expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Edit as text/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Delete deck" })).not.toBeInTheDocument();
      // The view tabs stay out of the menu.
      expect(screen.getByRole("button", { name: "List" })).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "More deck actions" }));
      expect(screen.getByRole("button", { name: /Edit as text/ })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Strengthen/ })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Link Moxfield" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Duplicate" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Delete deck" })).toBeInTheDocument();

      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("button", { name: /Edit as text/ })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "More deck actions" }));
      fireEvent.mouseDown(screen.getByText("Sol Ring"));
      expect(screen.queryByRole("button", { name: /Edit as text/ })).not.toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });
});

// docs/decks.md "Deckbuilder UI": on a phone the toolbar is not sticky but
// stays positioned (the ⋯ menu's anchor). jsdom lays nothing out, so this
// reads the stylesheet: a positioned toolbar applies the sticky `top`
// offsets, which drew the row 44px below its slot, over the tag filter.
describe("Deckbuilder phone toolbar stylesheet", () => {
  it("undoes the sticky offsets, first-child variant included, where the toolbar is relative", () => {
    const phone = deckbuilderCss.replace(/\/\*[\s\S]*?\*\//g, "").split("@media (max-width: 760px)")[1].split("\n}")[0];
    const rule = phone.match(/([^{}]*\.db-toolbar[^{}]*)\{([^}]*)\}/);
    expect(rule?.[2]).toMatch(/position:\s*relative/);
    expect(rule?.[2]).toMatch(/top:\s*auto/);
    expect(rule?.[1].split(",").map((sel) => sel.trim())).toEqual([".db-toolbar", ".db-list > .db-toolbar:first-child"]);
  });
});

// docs/decks.md "Deckbuilder UI": on a phone the header is one row — the
// name field gives way and the buttons keep their words on one line
// ("Save & Play" drew on three lines, "← Decks" on two).
describe("Deckbuilder phone header stylesheet", () => {
  it("keeps the back, save and play buttons from wrapping", () => {
    const phone = deckbuilderCss.replace(/\/\*[\s\S]*?\*\//g, "").split("@media (max-width: 760px)")[1].split("\n}")[0];
    const rule = phone.match(/([^{}]*\.db-play[^{}]*)\{([^}]*)\}/);
    expect(rule?.[1].split(",").map((sel) => sel.trim())).toEqual([".db-back", ".db-save", ".db-play"]);
    expect(rule?.[2]).toMatch(/white-space:\s*nowrap/);
    expect(rule?.[2]).toMatch(/flex:\s*none/);
  });
});

// docs/decks.md "Deckbuilder UI": a tile is too small to read, so a mouse
// resting on one shows the card large beside it — on a desktop only.
describe("Deckbuilder tile hover preview", () => {
  const withArt = {
    ...PRECON,
    mainboard: [{ name: "Sol Ring", count: 1, image: "sol-large.jpg", image_small: "sol-small.jpg" }],
  } as unknown as PreconDeck;
  const tile = () => screen.getAllByRole("button", { name: (n) => n.startsWith("Sol Ring") })[0];

  beforeEach(() => {
    vi.mocked(api.getPrecon).mockResolvedValue(withArt);
    localStorage.setItem("fullpod.deckView", "cards");
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows the card's large image after a rest and drops it on leave", async () => {
    const media = vi.spyOn(window, "matchMedia").mockImplementation((q: string) => ({ matches: true, media: q }) as MediaQueryList);
    open({ kind: "precon", precon_id: "pc-1" });
    await screen.findByText("Corrupting Influence");
    expect(tile()).toBeInTheDocument();
    vi.useFakeTimers();

    fireEvent.mouseEnter(tile());
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument(); // not on a pass across the grid
    act(() => vi.advanceTimersByTime(400));
    const preview = screen.getByRole("tooltip", { name: "Sol Ring" });
    expect(within(preview).getByRole("img")).toHaveAttribute("src", "sol-large.jpg");

    fireEvent.mouseLeave(tile());
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    media.mockRestore();
  });

  it("never shows on a touch screen", async () => {
    open({ kind: "precon", precon_id: "pc-1" });
    await screen.findByText("Corrupting Influence");
    vi.useFakeTimers();
    fireEvent.mouseEnter(tile());
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });
});

// docs/decks.md "Import, validation, export": the last legendary creature is
// the commander, blank line or not — the editor's hint says so.
describe("Deckbuilder edit as text", () => {
  it("says the commander goes last, the blank line optional", async () => {
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("Sol Ring")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Edit as text/ }));
    expect(screen.getByText(/the commander last/)).toBeInTheDocument();
  });
});

// "No card matches." answers a search that came back; while one is out (or
// the field is ahead of the debounce) the popup says nothing (#85).
describe("Deckbuilder search in flight", () => {
  it("holds the no-match line until the search resolves", async () => {
    let answer: (cards: Card[]) => void = () => {};
    vi.mocked(api.searchCards).mockImplementation(() => new Promise<Card[]>((r) => { answer = r; }));
    open({ kind: "deck", deck_id: "d-1" });
    expect(await screen.findByText("4 cards")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search cards"), { target: { value: "zzz" } });
    await new Promise((r) => setTimeout(r, 400));
    expect(screen.queryByText("No card matches.")).not.toBeInTheDocument();
    await act(async () => answer([]));
    expect(await screen.findByText("No card matches.")).toBeInTheDocument();
  });
});
