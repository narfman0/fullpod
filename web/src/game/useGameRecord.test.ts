import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { GameEvent } from "../types";
import { useGameRecord } from "./useGameRecord";

let seq = 0;
const ev = (type: string, data: Record<string, unknown> = {}, seat?: string) => ({ seq: ++seq, type, seat, data }) as unknown as GameEvent;
const asked = (id: string, kind: string) => ev("decision.requested", { request_id: id, kind, options: [] }, "You");
const taken = (id: string) => ev("decision.taken", { request_id: id, choice: "idx:0" }, "You");
const pendingOf = (events: GameEvent[]) => renderHook(() => useGameRecord(events, "You", ["You"])).result.current.pending;

// #51: the question a park left open was re-asked by the resume under a new id.
describe("useGameRecord pending", () => {
  const parked = [asked("p0", "priority"), ev("game.parked"), ev("game.resumed"), asked("p1", "priority")];

  it("is nothing between a resumed game's answer and its next prompt", () => {
    expect(pendingOf([...parked, taken("p1")])).toBeNull();
  });

  it("is never the question asked before the park", () => {
    const paying = [...parked, taken("p1"), asked("m1", "mana"), taken("m1")];
    expect(pendingOf(paying)).toBeNull();
    expect(pendingOf([...paying, asked("m2", "mana")])?.request_id).toBe("m2");
  });

  it("hands an older open request back when a newer one is answered", () => {
    const events = [asked("e1", "priority"), ev("undo.requested"), asked("u1", "confirm"), taken("u1")];
    expect(pendingOf(events)?.request_id).toBe("e1");
  });
});
