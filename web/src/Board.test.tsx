import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, type MockInstance, vi } from "vitest";
import { commanderDamageTaken, type Focus, NO_MARKS, pileSignature, Table } from "./Board";
import type { BoardCard, BoardPlayer } from "./types";

const SKRELV = "Skrelv, Defector Mite (CPU)";

// Two seats with one label (report fe89b4428f), told apart only by `seat`;
// their lives differ so a test can see which board it is looking at.
const BOARD = [
  { name: "tester", seat: "You", life: 40, is_you: true, turn_order: 0 },
  {
    name: SKRELV,
    seat: "AI-1",
    life: 27,
    turn_order: 1,
    commanders: [{ name: "Skrelv, Defector Mite", zone: "battlefield", damage_dealt: { "CPU2-1": 5 } }],
  },
  { name: SKRELV, seat: "AI-2", life: 33, turn_order: 2 },
] as BoardPlayer[];
const USERS = { "You-1": "You", "CPU1-1": "AI-1", "CPU2-1": "AI-2" };

const handlers = { onTap: () => {}, onHold: () => {} };

function table(focus: Focus, setFocus: (f: Focus) => void = () => {}) {
  return render(<Table board={BOARD} images={() => undefined} handlers={handlers} focus={focus} setFocus={setFocus} seatOfUser={USERS} />);
}

// React's complaint about a repeated key is how a label-keyed ring went wrong.
let errors: MockInstance<typeof console.error>;
beforeEach(() => {
  errors = vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  expect(errors.mock.calls.filter((c) => String(c[0]).includes("same key"))).toEqual([]);
  errors.mockRestore();
});

describe("two seats sharing a label", () => {
  it("are two ring tiles", () => {
    const { container } = table(null);
    const tiles = container.querySelectorAll(".ring .seat");
    expect(tiles).toHaveLength(2);
    expect([...tiles].map((t) => t.querySelector(".life")?.textContent)).toEqual(["♥ 27", "♥ 33"]);
  });

  it("focus the seat that was tapped, not the first with its name", () => {
    const setFocus = vi.fn();
    const { container } = table(null, setFocus);
    fireEvent.click(container.querySelectorAll(".ring .seat-mini")[1]);
    expect(setFocus).toHaveBeenCalledWith({ player: "AI-2" });
  });

  it("open the right board when one is focused, with the other on the rail", () => {
    const setFocus = vi.fn();
    const { container } = table({ player: "AI-2" }, setFocus);
    expect(container.querySelector(".table-focus .seat-head .life")?.textContent).toBe("♥ 33");
    const rail = screen.getAllByRole("button").filter((b) => b.classList.contains("rail-seat"));
    expect(rail.map((b) => b.textContent)).toEqual(["You ♥ 40", `${SKRELV} ♥ 27`]);
    fireEvent.click(rail[1]);
    expect(setFocus).toHaveBeenCalledWith({ player: "AI-1" });
  });

  it("each take their own commander damage, by engine username", () => {
    const taken = commanderDamageTaken(BOARD, USERS);
    expect([...taken.keys()]).toEqual(["AI-2"]);
    expect(taken.get("AI-2")).toEqual([{ from: SKRELV, commander: "Skrelv, Defector Mite", n: 5 }]);
    const { container } = table(null);
    const tiles = container.querySelectorAll(".ring .seat");
    expect(tiles[0].querySelector(".pctr-cdmg")).toBeNull();
    expect(tiles[1].querySelector(".pctr-cdmg")?.textContent).toContain("5");
  });
});

// #78: the server keeps `rules` only where the printed card can't stand in.
describe("battlefield stacking without printed text", () => {
  const forest = (id: string, extra: Partial<BoardCard> = {}): BoardCard => ({ id, name: "Forest", types: ["Land"], tapped: false, ...extra });
  it("stacks identical plain cards that came without rules", () => {
    expect(pileSignature(forest("p1"))).toBe(pileSignature(forest("p2")));
  });
  it("keeps a modified card out of the plain cards' pile, and with its own kind", () => {
    const urborged = (id: string) => forest(id, { modified: true, rules: ["{T}: Add {G}.", "{T}: Add {B}."] });
    expect(pileSignature(urborged("p3"))).not.toBe(pileSignature(forest("p1")));
    expect(pileSignature(urborged("p3"))).toBe(pileSignature(urborged("p4")));
  });
  it("keeps cards whose kept rules differ apart", () => {
    const plain = forest("p5", { rules: ["{T}: Add {G}."] });
    expect(pileSignature(plain)).not.toBe(pileSignature(forest("p6", { rules: ["{T}: Add {G}.", "{T}: Add {B}."] })));
  });
});

describe("attackers name their defender (#89)", () => {
  it("badges an opponent's attacker with whom it attacks and lights that seat on hover", () => {
    const board = BOARD.map((p) =>
      p.seat === "AI-2" ? { ...p, battlefield: [{ id: "p1", name: "Grizzly Bears", types: ["Creature"], tapped: true }] } : p,
    ) as BoardPlayer[];
    const marks = { ...NO_MARKS, attacking: new Set(["p1"]), attacks: new Map([["p1", { seat: "You", label: "tester" }]]) };
    const { container } = render(<Table board={board} images={() => undefined} marks={marks} handlers={handlers} focus={null} setFocus={() => {}} seatOfUser={USERS} />);
    const badge = screen.getByTitle("Attacking tester");
    expect(badge.textContent).toContain("⚔");
    const head = container.querySelector<HTMLElement>('.seat-head[data-seat-id="You"]');
    expect(head?.classList.contains("defending-lit")).toBe(false);
    fireEvent.mouseEnter(badge);
    expect(head?.classList.contains("defending-lit")).toBe(true);
    fireEvent.mouseLeave(badge);
    expect(head?.classList.contains("defending-lit")).toBe(false);
  });
});
