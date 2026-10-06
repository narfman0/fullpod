import { describe, expect, it, vi } from "vitest";
import { latestBoard } from "./Board";
import { applyDelta, boardDigest, canonicalJson, checkBoard, foldBoards } from "./boardFold";
import type { BoardDelta, BoardPlayer, GameEvent } from "./types";

// Written by the server (`board_delta.encode`, Python): a seat's first board
// from empty, then a delta that reorders the seats, adds a zone, moves a card
// from hand to the battlefield (same id, landing mid-row), taps one, drops a
// field. The digests are the server's: the client's canonical JSON must hash
// to the same bytes, non-ASCII names and an escaped newline included.
const A = [
  { name: "Jöhn “Q”", seat: "You", is_you: true, life: 40, hand: [{ id: "p1", name: "Æther Vial", rules: ["{T}: Put a creature card\n"] }], battlefield: [{ id: "p2", name: "Forest", tapped: false }, { id: "p3", name: "Sol Ring", counters: { charge: 2 } }], land_drops: { used: 0, per_turn: 1 } },
  { name: "Rival", seat: "AI-1", life: 38, battlefield: [{ id: "q1", name: "Island" }] },
] as unknown as BoardPlayer[];
const B = [
  { name: "Rival", seat: "AI-1", life: 38, battlefield: [{ id: "q1", name: "Island" }], exile: [{ id: "q9", name: "Bear" }] },
  { name: "Jöhn “Q”", seat: "You", is_you: true, life: 39, hand: [], battlefield: [{ id: "p2", name: "Forest", tapped: true }, { id: "p1", name: "Æther Vial", tapped: false }, { id: "p3", name: "Sol Ring", counters: { charge: 2 } }] },
] as unknown as BoardPlayer[];
const D1: BoardDelta = { seats: ["You", "AI-1"], add: { You: A[0], "AI-1": A[1] }, digest: "646cb2c7df50a8d7" };
const D2 = {
  seats: ["AI-1", "You"],
  players: {
    "AI-1": { set: { exile: [{ id: "q9", name: "Bear" }] } },
    You: { set: { life: 39 }, unset: ["land_drops"], zones: { hand: { remove: ["p1"] }, battlefield: { add: [{ id: "p1", name: "Æther Vial", tapped: false }], change: { p2: { set: { tapped: true } } }, at: [1] } } },
  },
  digest: "7a4453035ef9994a",
} as unknown as BoardDelta;

let seq = 0;
const board = (data: Record<string, unknown>, seat = "You") => ({ seq: ++seq, ts: 0, type: "board.state", seat, data }) as GameEvent;
const msg = (text: string) => ({ seq: ++seq, ts: 0, type: "engine.message", data: { text } }) as GameEvent;

describe("boardFold", () => {
  it("folds the server's deltas to the server's boards", () => {
    const a = applyDelta([], D1);
    expect(a).toEqual(A);
    const b = applyDelta(a, D2);
    expect(b).toEqual(B);
    expect(a).toEqual(A); // never changed in place
    expect(b[0].battlefield).toBe(a[1].battlefield); // what didn't change is shared
  });

  it("hashes a board the way the server does", async () => {
    expect(canonicalJson({ b: [1, "x\n"], a: { d: true, c: null } })).toBe('{"a":{"c":null,"d":true},"b":[1,"x\\n"]}');
    expect(await boardDigest(A)).toBe(D1.digest);
    expect(await boardDigest(B)).toBe(D2.digest);
  });

  it("says so loudly when a fold goes wrong", async () => {
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    const e = board({ board_delta: D2 });
    expect(await checkBoard(B, e)).toBe(true);
    expect(await checkBoard(A, e)).toBe(false);
    expect(err).toHaveBeenCalledOnce();
    err.mockRestore();
  });

  it("reads a full board as replace, and extends as the stream grows", () => {
    const events = [board({ board_delta: D1 }), msg("x"), board({ board_delta: D2 })];
    expect(latestBoard(events, "You")).toEqual(B);
    const legacy = [board({ board: A }), board({ board: B })]; // a record from before #76
    expect(latestBoard(legacy, "You")).toEqual(B);
    // A live game appends: the fold so far is kept, only the new event folded.
    const more = [...events, board({ board_delta: { players: { You: { set: { life: 1 } } }, digest: "x" } })];
    const folded = foldBoards(more);
    expect(folded.bySeq.get(events[2].seq)).toBe(foldBoards(events).bySeq.get(events[2].seq));
    expect(latestBoard(more, "You")?.find((p) => p.seat === "You")?.life).toBe(1);
  });

  it("keeps each seat's run of boards apart", () => {
    const events = [board({ board_delta: D1 }, "You"), board({ board: B }, "P2"), board({ board_delta: { players: { "AI-1": { set: { life: 5 } } } } }, "You")];
    expect(latestBoard(events, "You")?.find((p) => p.seat === "AI-1")?.life).toBe(5);
    expect(latestBoard(events, "P2")).toEqual(B);
  });

  it("starts from a socket's board.sync (a full board) when it has nothing before it", () => {
    const sync = { seq: 40, ts: 0, type: "board.state", seat: "You", data: { board: A, sync: true } } as GameEvent;
    const after = { seq: 41, ts: 0, type: "board.state", seat: "You", data: { board_delta: { ...D2, seats: undefined, players: { You: D2.players!.You } } } } as GameEvent;
    expect(latestBoard([sync, after], "You")?.[0].battlefield?.map((c) => c.id)).toEqual(["p2", "p1", "p3"]);
  });
});
