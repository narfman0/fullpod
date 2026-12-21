import { describe, expect, it } from "vitest";
import { NO_MARKS } from "../Board";
import type { GameEvent } from "../types";
import { combatAttacks, withAttacks } from "./combat";

const LABELS: Record<string, string> = { You: "tester", "AI-2": "Kraum", "AI-3": "Mayael" };
const seatLabel = (seat?: string) => (seat ? LABELS[seat] ?? seat : "");
const board = (combat: unknown): GameEvent => ({ seq: 9, ts: 0, type: "board.state", data: { combat } }) as GameEvent;

describe("combatAttacks", () => {
  it("marks every attacker with the seat it attacks, by label", () => {
    const attacks = combatAttacks(
      board([
        { attackers: [{ id: "p1" }, { id: "p2" }], defending: "You" },
        { attackers: [{ id: "p3" }], defending: "AI-2" },
        { attackers: [{ id: "p4" }], defending: "AI-3", defender: "Jace" },
        { attackers: [{ id: "p5" }], defender: "Somebody" },
      ]),
      seatLabel,
    );
    expect(attacks.get("p1")).toEqual({ seat: "You", label: "tester" });
    expect(attacks.get("p2")?.label).toBe("tester");
    expect(attacks.get("p3")).toEqual({ seat: "AI-2", label: "Kraum" });
    expect(attacks.get("p4")).toEqual({ seat: "AI-3", label: "Jace (Mayael)" });
    expect(attacks.get("p5")).toEqual({ seat: undefined, label: "Somebody" });
  });

  it("is empty with no combat on the board", () => {
    expect(combatAttacks(null, seatLabel).size).toBe(0);
    expect(combatAttacks(board(undefined), seatLabel).size).toBe(0);
  });
});

describe("withAttacks", () => {
  it("folds the board's attackers into the decision's marks", () => {
    const marks = { ...NO_MARKS, attacking: new Set(["mine"]) };
    const shown = withAttacks(marks, combatAttacks(board([{ attackers: [{ id: "p1" }], defending: "AI-3" }]), seatLabel));
    expect([...shown.attacking].sort()).toEqual(["mine", "p1"]);
    expect(shown.attacks?.get("p1")?.label).toBe("Mayael");
    expect(withAttacks(marks, new Map())).toBe(marks);
  });
});
