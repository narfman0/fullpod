import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { BoardPlayer, DecisionRequest } from "../types";
import { useDecision } from "./useDecision";

const SKRELV = "Skrelv, Defector Mite (CPU)";
const BOARD = [
  { name: "matt", seat: "You", life: 40, is_you: true },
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
        { id: "idx:0", label: "matt", ref: { kind: "target", player: "matt", seat: "You" } },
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
        options: [{ id: "idx:0", label: "matt", ref: { kind: "target", player: "matt" } }],
      } as DecisionRequest,
      { matt: "You" },
    );
    expect(d.playerTargets.get("You")?.id).toBe("idx:0");
  });
});
