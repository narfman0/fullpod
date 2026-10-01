import { describe, expect, it, vi } from "vitest";
import type { BoardPlayer, DecisionRequest } from "../types";
import { continuingFor } from "./continuing";

// The board the prompts below ask from: your graveyard holds four cards, an
// opponent's one, and your hand two.
const BOARD = [
  {
    name: "You",
    seat: "You",
    is_you: true,
    graveyard: [
      { id: "g1", name: "Three Visits" },
      { id: "g2", name: "Ghost Quarter" },
      { id: "g3", name: "Fellwar Stone" },
      { id: "g4", name: "Talisman of Curiosity" },
    ],
    hand: [
      { id: "h1", name: "Island" },
      { id: "h2", name: "Forest" },
    ],
  },
  { name: "Opponent", seat: "AI-1", graveyard: [{ id: "o1", name: "Llanowar Elves" }] },
] as unknown as BoardPlayer[];

const offer = (...ids: string[]) => ids.map((id) => ({ id, label: id, ref: { kind: "card", card: id } }));

function target(over: Partial<DecisionRequest>): DecisionRequest {
  return { request_id: "r1", kind: "target", message: "", options: [], ...over } as DecisionRequest;
}

// Report b93415d5ba, events 1644–1659: Tasigur's delve, one pick per round.
const DELVE = target({
  message: "Select cards from your graveyard (selected 0 of 4)",
  search_zone: "graveyard",
  required: false,
  can_cancel: true,
  done_text: "Done",
  options: [...offer("g1", "g2", "g3", "g4"), { id: "no", label: "Done" }],
});

describe("continuingFor", () => {
  it("holds a delve's graveyard sheet open from its first round", () => {
    const finish = vi.fn();
    const c = continuingFor(DELVE, BOARD, finish);
    expect(c).toMatchObject({ seat: "You", zone: "graveyard", chosen: 0, finish: { label: "Cancel" } });
    c?.finish?.onClick();
    expect(finish).toHaveBeenCalledOnce();
  });

  it("counts the picks and labels the button with the engine's Done once one is made", () => {
    const round2 = { ...DELVE, message: "Select cards from your graveyard (selected 1 of 4)", chosen: ["g1"] };
    expect(continuingFor(round2, BOARD, () => {})).toMatchObject({ seat: "You", zone: "graveyard", chosen: 1, finish: { label: "Done" } });
  });

  it("holds on a pick already made even when the message doesn't say how many", () => {
    const p = target({ message: "Choose cards to exile", search_zone: "graveyard", chosen: ["g2"], options: offer("g1", "g3") });
    expect(continuingFor(p, BOARD)).toMatchObject({ zone: "graveyard", chosen: 1 });
  });

  it("has no button when the prompt can't be declined", () => {
    expect(continuingFor(DELVE, BOARD)?.finish).toBeUndefined();
  });

  it("holds a several-card discard from the hand", () => {
    const p = target({ message: "Select cards to discard (selected 0 of 2, min 2)", search_zone: "hand", options: offer("h1", "h2") });
    expect(continuingFor(p, BOARD)).toMatchObject({ seat: "You", zone: "hand" });
  });

  it("lets a one-card graveyard target close on its tap (Regrowth)", () => {
    const p = target({ message: "Select a card from your graveyard", search_zone: "graveyard", required: true, options: offer("g1", "g2", "g3", "g4") });
    expect(continuingFor(p, BOARD, () => {})).toBeNull();
  });

  it("lets an up-to-one target close too, though the engine sends Done before its pick", () => {
    // HumanPlayer.getOptions puts "Done" on any round whose picks meet the
    // minimum, so a min-0 one-card target has done_text from the start.
    const p = target({
      message: "Select up to one card from your graveyard",
      search_zone: "graveyard",
      required: false,
      done_text: "Done",
      options: [...offer("g1", "g2"), { id: "no", label: "Done" }],
    });
    expect(continuingFor(p, BOARD, () => {})).toBeNull();
  });

  it("leaves a divide to the action bar", () => {
    const p = { ...DELVE, divide: { total: 3, what: "damage" as const, max_targets: 3, chosen: [], text: "3 damage divided" } };
    expect(continuingFor(p, BOARD)).toBeNull();
  });

  it("leaves a library search to its own panel", () => {
    const p = target({ message: "Select cards (selected 0 of 2)", search_zone: "hidden", options: offer("l1", "l2") });
    expect(continuingFor(p, BOARD)).toBeNull();
  });

  it("holds nothing when the cards come from two seats' graveyards", () => {
    const p = { ...DELVE, options: offer("g1", "o1") };
    expect(continuingFor(p, BOARD)).toBeNull();
  });

  it("finds the opponent's graveyard when that is where the cards are", () => {
    const p = target({ message: "Select cards (selected 0 of 2)", search_zone: "graveyard", options: offer("o1") });
    expect(continuingFor(p, BOARD)).toMatchObject({ seat: "AI-1", zone: "graveyard" });
  });

  it("holds nothing with no target pending", () => {
    expect(continuingFor(null, BOARD)).toBeNull();
    expect(continuingFor({ ...DELVE, kind: "priority" }, BOARD)).toBeNull();
  });
});
