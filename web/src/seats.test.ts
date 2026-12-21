import { describe, expect, it } from "vitest";
import { seatedBoard, seatIds, seatKey } from "./seats";
import type { BoardPlayer, GameEvent } from "./types";

const SKRELV = "Skrelv, Defector Mite (CPU)";

const created = (data: Record<string, unknown>) => ({ seq: 1, type: "game.created", data }) as unknown as GameEvent;

// Report fe89b4428f: two seats a record names alike (docs/board-ui.md "Seats are ids").
describe("seatedBoard", () => {
  it("keeps a board that carries its own seats as it is", () => {
    const board = [
      { name: "tester", seat: "You", life: 40, is_you: true },
      { name: SKRELV, seat: "AI-1", life: 40 },
      { name: SKRELV, seat: "AI-2", life: 33 },
    ] as BoardPlayer[];
    expect(seatedBoard(board, { ofUser: {}, ofLabel: {} })).toBe(board);
  });

  it("gives an older record's board, with labels only, a distinct seat per player", () => {
    const board = [
      { name: "tester", life: 40, is_you: true },
      { name: SKRELV, life: 40 },
      { name: SKRELV, life: 33 },
    ] as BoardPlayer[];
    const ids = seatIds([created({ seat_labels: { You: "tester", "AI-1": SKRELV, "AI-2": SKRELV } })]);
    const seated = seatedBoard(board, ids)!;
    expect(seated.map(seatKey)).toEqual(["You", "AI-1", "AI-1#2"]);
    expect(new Set(seated.map(seatKey)).size).toBe(3);
    expect(seated.map((p) => p.life)).toEqual([40, 40, 33]);
  });

  it("falls back to the name for a board with no seat and no labels", () => {
    const seated = seatedBoard([{ name: "Jon", life: 40 }] as BoardPlayer[], { ofUser: {}, ofLabel: {} })!;
    expect(seated.map(seatKey)).toEqual(["Jon"]);
  });
});

describe("seatIds", () => {
  it("joins an engine username to its seat through seat_users, not the label", () => {
    const ids = seatIds([
      created({
        seat_labels: { You: "tester", "AI-1": SKRELV, "AI-2": SKRELV },
        seat_users: { You: "You-1", "AI-1": "CPU1-1", "AI-2": "CPU2-1" },
        display: { "You-1": "tester", "CPU1-1": SKRELV, "CPU2-1": SKRELV },
      }),
    ]);
    expect(ids.ofUser).toEqual({ "You-1": "You", "CPU1-1": "AI-1", "CPU2-1": "AI-2" });
    expect(ids.ofLabel[SKRELV]).toBe("AI-1"); // the first seat keeps a shared label
  });

  it("reads an older record's usernames through display and seat_labels", () => {
    const ids = seatIds([created({ seat_labels: { You: "tester" }, display: { "You-1": "tester" } })]);
    expect(ids.ofUser).toEqual({ "You-1": "You" });
  });
});
