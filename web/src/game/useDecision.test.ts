import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { BoardPlayer, DecisionRequest } from "../types";
import { useDecision } from "./useDecision";

const SKRELV = "Skrelv, Defector Mite (CPU)";
const BOARD = [
  { name: "tester", seat: "You", life: 40, is_you: true },
  { name: SKRELV, seat: "AI-1", life: 27 },
  { name: SKRELV, seat: "AI-2", life: 33 },
] as BoardPlayer[];

function decide(pending: DecisionRequest, seatOfLabel: Record<string, string> = {}) {
  return renderHook(() =>
    useDecision({
      pending,
      board: BOARD,
      seatOfLabel,
      cards: new Map(),
      byId: new Map(),
      deckCards: [],
      stackItems: [],
      highlight: new Set(),
      sendDecision: () => {},
    }),
  ).result.current;
}

describe("useDecision playerTargets", () => {
  it("keeps both options when two seats share a label", () => {
    const d = decide({
      request_id: "r1",
      kind: "target",
      message: "Select target player",
      options: [
        { id: "idx:0", label: "tester", ref: { kind: "target", player: "tester", seat: "You" } },
        { id: "idx:1", label: SKRELV, ref: { kind: "target", player: SKRELV, seat: "AI-1" } },
        { id: "idx:2", label: SKRELV, ref: { kind: "target", player: SKRELV, seat: "AI-2" } },
      ],
    } as DecisionRequest);
    expect([...d.playerTargets].map(([seat, o]) => [seat, o.id])).toEqual([
      ["You", "idx:0"],
      ["AI-1", "idx:1"],
      ["AI-2", "idx:2"],
    ]);
  });

  it("finds an older option's seat through its label", () => {
    const d = decide(
      {
        request_id: "r1",
        kind: "target",
        message: "Select target player",
        options: [{ id: "idx:0", label: "tester", ref: { kind: "target", player: "tester" } }],
      } as DecisionRequest,
      { tester: "You" },
    );
    expect(d.playerTargets.get("You")?.id).toBe("idx:0");
  });
});

// A mana prompt (docs/board-ui.md "Paying with several sources"): the seat's
// suggested payment opens selected and Pay answers with the whole selection;
// a tap on a source adds or removes it; a dual's one fitting colour is picked
// by the tap and the other through the card's menu; floating mana is a chip.
const MANA_BOARD = [
  {
    name: "tester",
    seat: "You",
    life: 40,
    is_you: true,
    battlefield: [
      { id: "p1", name: "Forest" },
      { id: "p2", name: "Island" },
      { id: "p3", name: "Breeding Pool" },
      { id: "p4", name: "Sol Ring" },
    ],
  },
] as unknown as BoardPlayer[];
const MANA_PROMPT = {
  request_id: "m1",
  kind: "mana",
  message: "Pay {1}{G}Grizzly Bears",
  cost: "{1}{G}",
  paying_for: "Grizzly Bears",
  options: [
    { id: "idx:0", label: "Forest — {T}: Add {G}.", detail: "{T}: Add {G}.", produces: "{G}", ref: { card: "p1", kind: "tap_source", name: "Forest" } },
    { id: "idx:1", label: "Island — {T}: Add {U}.", detail: "{T}: Add {U}.", produces: "{U}", ref: { card: "p2", kind: "tap_source", name: "Island" } },
    { id: "idx:2", label: "Breeding Pool — {T}: Add {G}.", detail: "{T}: Add {G}.", produces: "{G}", ref: { card: "p3", kind: "tap_source", name: "Breeding Pool" } },
    { id: "idx:3", label: "Breeding Pool — {T}: Add {U}.", detail: "{T}: Add {U}.", produces: "{U}", ref: { card: "p3", kind: "tap_source", name: "Breeding Pool" } },
    { id: "idx:4", label: "Sol Ring — {T}: Add {C}{C}.", detail: "{T}: Add {C}{C}.", produces: "{C}{C}", ref: { card: "p4", kind: "tap_source", name: "Sol Ring" } },
    { id: "idx:5", label: "Red", pool: { count: 2 } },
    { id: "no", label: "Cancel" },
  ],
} as DecisionRequest;

function manaHook(pending: DecisionRequest, sent: string[] = []) {
  const byId = new Map(MANA_BOARD[0].battlefield!.map((c) => [c.id!, c]));
  return renderHook(() =>
    useDecision({
      pending,
      board: MANA_BOARD,
      seatOfLabel: {},
      cards: new Map(),
      byId,
      deckCards: [],
      stackItems: [],
      highlight: new Set(),
      sendDecision: (_id, choice) => sent.push(choice),
    }),
  );
}

describe("useDecision mana payment", () => {
  it("opens with the suggestion selected and Pay sends it as one answer", () => {
    const sent: string[] = [];
    const { result } = manaHook({ ...MANA_PROMPT, suggested: ["idx:0", "idx:1"] } as DecisionRequest, sent);
    expect(result.current.manaSelected).toEqual(["idx:0", "idx:1"]);
    expect(result.current.manaSuggested).toBe(true);
    expect(result.current.manaTally.covered).toBe(true);
    expect(result.current.marks.selected).toEqual(new Set(["p1", "p2"]));
    act(() => result.current.payMana());
    expect(sent).toEqual(["pay:0,1"]);
  });

  it("without a suggestion nothing is selected and a tap picks a source", () => {
    const { result } = manaHook(MANA_PROMPT);
    expect(result.current.manaSelected).toEqual([]);
    expect(result.current.manaSuggested).toBe(false);
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![0]));
    expect(result.current.manaSelected).toEqual(["idx:0"]);
    expect(result.current.manaTally.short).toBe(1);
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![0]));
    expect(result.current.manaSelected).toEqual([]);
  });

  it("a dual is tappable: its one fitting colour is picked, and the menu picks the other", () => {
    const { result } = manaHook(MANA_PROMPT);
    // {1}{G} with nothing selected: green and blue both pay a pip, so the menu asks.
    const pool = MANA_BOARD[0].battlefield![2];
    expect(result.current.refMap.has("p3")).toBe(true);
    act(() => result.current.onTap(pool));
    expect(result.current.cardMenu).toBe("p3");
    expect(result.current.cardMenuOptions.map((o) => o.id)).toEqual(["idx:2", "idx:3"]);
    act(() => result.current.pick("idx:3"));
    expect(result.current.manaSelected).toEqual(["idx:3"]);
    // Only {G} left: the Forest's tap, and the dual's green would fit too —
    // but tapping the selected dual takes it out instead.
    act(() => result.current.onTap(pool));
    expect(result.current.manaSelected).toEqual([]);
    // Forest selected, {1} owed: either colour of the dual pays it, so the tap picks (one kind of fit).
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![0]));
    act(() => result.current.onTap(pool));
    expect(result.current.cardMenu).toBe("p3");
    expect(result.current.manaSelected).toEqual(["idx:0"]);
    // Island selected, {G} owed: the dual's green is the one fit.
    act(() => result.current.closeCardMenu());
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![0]));
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![1]));
    act(() => result.current.onTap(pool));
    expect(result.current.manaSelected).toEqual(["idx:1", "idx:2"]);
    expect(result.current.manaTally.covered).toBe(true);
  });

  it("floating mana is a chip, not a button: on spends what the cost still wants", () => {
    const sent: string[] = [];
    const { result } = manaHook(MANA_PROMPT, sent);
    expect(result.current.looseOptions.map((o) => o.id)).toEqual([]);
    expect(result.current.poolOptions.map((p) => [p.option.id, p.selected, p.count])).toEqual([["idx:5", 0, 2]]);
    act(() => result.current.onTap(MANA_BOARD[0].battlefield![0]));
    act(() => result.current.togglePool("idx:5"));
    expect(result.current.manaSelected).toEqual(["idx:0", "idx:5"]);
    expect(result.current.manaTally.covered).toBe(true);
    act(() => result.current.payMana());
    expect(sent).toEqual(["pay:0,5"]);
    act(() => result.current.togglePool("idx:5"));
    expect(result.current.manaSelected).toEqual(["idx:0"]);
  });

  it("a pool pip in the suggestion counts once per pip", () => {
    const { result } = manaHook({ ...MANA_PROMPT, cost: "{R}{R}", suggested: ["idx:5", "idx:5"] } as DecisionRequest);
    expect(result.current.poolOptions[0]).toMatchObject({ selected: 2, count: 2 });
    expect(result.current.manaTally).toMatchObject({ made: 2, owed: 2, covered: true });
  });
});

// Blocking (docs/board-ui.md "Blocking"), report 32f3a1b6c0: Squallmonger
// ("any player may activate") attacks, so the blockers window offers its
// ability beside the two Zombies' `blocker` options. Only `blocker` options
// are creatures that may block, and a tap on the attacker with a blocker
// picked assigns the block.
const BLOCK_BOARD = [
  {
    name: "tester",
    seat: "You",
    life: 40,
    is_you: true,
    battlefield: [
      { id: "p413", name: "Zombie Token" },
      { id: "p414", name: "Zombie Token" },
      { id: "p20", name: "Island" },
      { id: "p21", name: "Swamp" },
    ],
  },
  { name: "Ghave", seat: "AI-1", life: 30, battlefield: [{ id: "p315", name: "Squallmonger" }] },
] as unknown as BoardPlayer[];
const BLOCK_PROMPT = {
  request_id: "b1",
  kind: "blockers",
  message: "Select blockers",
  incoming_attackers: [{ id: "p315", name: "Squallmonger" }],
  options: [
    { id: "idx:0", label: "Zombie Token", ref: { card: "p413", kind: "blocker", name: "Zombie Token", can_block: ["p315"] } },
    { id: "idx:1", label: "Zombie Token", ref: { card: "p414", kind: "blocker", name: "Zombie Token", can_block: ["p315"] } },
    { id: "idx:2", label: "Island — {T}: Add {U}.", ref: { card: "p20", kind: "mana", name: "Island" } },
    { id: "idx:3", label: "Squallmonger — {2}: deals 1 damage…", ref: { card: "p315", kind: "activate", name: "Squallmonger" } },
    { id: "idx:4", label: "Swamp — {T}: Add {B}.", ref: { card: "p21", kind: "mana", name: "Swamp" } },
    { id: "no", label: "No blocks" },
  ],
} as unknown as DecisionRequest;

function blockHook(sent: string[] = []) {
  const byId = new Map(BLOCK_BOARD.flatMap((p) => p.battlefield ?? []).map((c) => [c.id!, c]));
  return renderHook(() =>
    useDecision({
      pending: BLOCK_PROMPT,
      board: BLOCK_BOARD,
      seatOfLabel: {},
      cards: new Map(),
      byId,
      deckCards: [],
      stackItems: [],
      highlight: new Set(),
      sendDecision: (_id, choice) => sent.push(choice),
    }),
  );
}

describe("useDecision blocking", () => {
  const [zombie1, zombie2] = BLOCK_BOARD[0].battlefield!;
  const squallmonger = BLOCK_BOARD[1].battlefield![0];

  it("a tap on an attacker that is also an option of yours assigns the block", () => {
    const sent: string[] = [];
    const { result } = blockHook(sent);
    act(() => result.current.onTap(zombie1));
    expect(result.current.pendingBlocker).toBe("p413");
    act(() => result.current.onTap(squallmonger));
    expect([...result.current.blocks]).toEqual([["p413", "p315"]]);
    expect(result.current.pendingBlocker).toBeNull();
    act(() => result.current.onTap(zombie2));
    act(() => result.current.onTap(squallmonger));
    expect([...result.current.blocks]).toEqual([
      ["p413", "p315"],
      ["p414", "p315"],
    ]);
    expect(sent).toEqual([]);
  });

  it("only blocker options enter the blocking maps", () => {
    const { result } = blockHook();
    expect([...result.current.legalBlocks.keys()]).toEqual(["p413", "p414"]);
    expect(result.current.cantBlock).toEqual([]);
    expect(result.current.nothingCanBlock).toBe(false);
    expect(result.current.marks.dimmed?.has("p20")).toBe(false);
  });

  it("with no blocker picked, a tap on the attacker does what it does at priority", () => {
    const sent: string[] = [];
    const { result } = blockHook(sent);
    act(() => result.current.onTap(squallmonger));
    expect(result.current.pendingBlocker).toBeNull();
    expect(sent).toEqual(["idx:3"]);
  });
});
