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

// #91: the loop banner's "Repeat ×N" and the "Repeating… · Stop" behind it.
describe("useGameRecord loop notice", () => {
  const record = (events: GameEvent[]) => renderHook(() => useGameRecord(events, "You", ["You"])).result.current;
  const turn = (n: number) => ev("engine.message", { text: `— Turn ${n} (tester) —` });
  const detected = (label: string) => ev("loop.detected", { key_label: label, repeats: 4 }, "You");
  const STEPS = ["Basalt Monolith (activate)", "{T}: Add {C}{C}{C}.", "Basalt Monolith (activate)", "Pay with Colorless ×3"];
  const repeatable = () => ev("loop.repeatable", { steps: STEPS }, "You");

  it("is the banner alone until the server has the round", () => {
    const notice = record([turn(17), detected("Basalt Monolith")]).loopNotice;
    expect(notice).toMatchObject({ label: "Basalt Monolith", repeats: 4, steps: null });
  });

  it("carries the round once offered, under a newer seq so a dismissed banner comes back with it", () => {
    const banner = detected("Basalt Monolith");
    const offer = repeatable();
    // A second action of the same round trips the detector after the offer:
    // the banner names it, the round is still the one on offer.
    const second = detected("{T}: Add {C}{C}{C}.");
    expect(record([turn(17), banner, offer]).loopNotice).toMatchObject({ seq: offer.seq, label: "Basalt Monolith", steps: STEPS });
    expect(record([turn(17), banner, offer, second]).loopNotice).toMatchObject({ seq: second.seq, label: "{T}: Add {C}{C}{C}.", steps: STEPS });
  });

  it("ends with the turn, and a round from before a park is not on offer", () => {
    expect(record([turn(17), detected("Basalt Monolith"), repeatable(), turn(18)]).loopNotice).toBeNull();
    const resumed = record([turn(17), detected("Basalt Monolith"), repeatable(), ev("game.parked"), ev("game.resumed")]).loopNotice;
    expect(resumed).toMatchObject({ label: "Basalt Monolith", steps: null });
  });

  it("ignores another seat's", () => {
    const theirs = [turn(17), ev("loop.detected", { key_label: "Kiki-Jiki", repeats: 4 }, "P2"), ev("loop.repeatable", { steps: ["x"] }, "P2")];
    expect(record(theirs).loopNotice).toBeNull();
  });

  it("says a repeat is running from its first line to the one that ends it", () => {
    const armed = ev("engine.message", { text: "Repeating the Basalt Monolith loop ×10", repeat: { times: 10, steps: STEPS } }, "You");
    const answer = ev("decision.taken", { choice: "idx:0", label: "Basalt Monolith (activate)" }, "You");
    const ended = ev("engine.message", { text: "Repeated the Basalt Monolith loop 10 times", repeat_ended: true, done: 10, times: 10 }, "You");
    expect(record([turn(17)]).repeating).toBeNull();
    expect(record([turn(17), armed, answer, answer]).repeating).toBe("Repeating the Basalt Monolith loop ×10");
    expect(record([turn(17), armed, answer, ended]).repeating).toBeNull();
    // It lives in the driver's memory: a park is its end, said or not.
    expect(record([turn(17), armed, answer, ev("game.parked"), ev("game.resumed")]).repeating).toBeNull();
    expect(record([turn(17), armed, answer, turn(18)]).repeating).toBeNull();
  });
});

// #113: a read of an unfinished game says `seeded`, never the seed.
describe("useGameRecord pausable", () => {
  const pausable = (created: Record<string, unknown>) =>
    renderHook(() => useGameRecord([ev("game.created", created)], "You", ["You"])).result.current.pausable;

  it("is the record's `seeded` when the seed itself is withheld", () => {
    expect(pausable({ seeded: true })).toBe(true);
    expect(pausable({ seeded: false })).toBe(false);
  });

  it("still reads a whole record's seed", () => {
    expect(pausable({ seed: 7 })).toBe(true);
    expect(pausable({ seed: null })).toBe(false);
    expect(pausable({})).toBe(false);
  });
});
