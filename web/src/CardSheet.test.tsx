import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CardDetail } from "./CardSheet";
import type { BoardCard, Card } from "./types";

// The card index's entry, as `/api/cards/by-name/` returns it (the live
// game's `cards` map and the replay's both hold these).
const SOL_RING = { name: "Sol Ring", type_line: "Artifact", mana_cost: "{1}", oracle_text: "{T}: Add {C}{C}.", image: "" } as Card;

// #78: a card that is its printed self reaches the board without `rules`.
describe("the card sheet's text", () => {
  it("is the printed text from the card index when the board sends no rules", () => {
    const card: BoardCard = { id: "p20", name: "Sol Ring", types: ["Artifact"], tapped: false, hints: [{ text: "Untapped" }] };
    render(<CardDetail card={card} info={SOL_RING} />);
    expect(screen.getByText("Printed text")).toBeTruthy();
    expect(screen.getByText(/Add/).closest("p")?.textContent).toContain("Add");
    expect(screen.getByText("Untapped")).toBeTruthy(); // hints always ride on the board
    expect(screen.queryByText("No rules text.")).toBeNull();
  });

  // #83: the engine names a foretold card "Foretell: <name>" for its
  // controller and sends no text for it; the server adds `printed_name`.
  it("is the printed card's text for a foretold card of yours, labelled face down", () => {
    const fireball = { name: "Delayed Blast Fireball", type_line: "Instant", mana_cost: "{1}{R}{R}", oracle_text: "Delayed Blast Fireball deals 2 damage to each opponent.", image: "" } as Card;
    const card: BoardCard = { id: "p17", name: "Foretell: Delayed Blast Fireball", face_down: true, face_down_kind: "foretell", printed_name: "Delayed Blast Fireball" };
    render(<CardDetail card={card} info={fireball} />);
    expect(screen.getByText("Printed text")).toBeTruthy();
    expect(screen.getByText(/deals 2 damage to each opponent/)).toBeTruthy();
    expect(screen.getByText("Foretold — only you can see this")).toBeTruthy();
    expect(screen.getAllByText("Delayed Blast Fireball").length).toBeGreaterThan(0); // the title is the card, not "Foretell: …"
    expect(screen.queryByText("No rules text.")).toBeNull();
  });

  it("says only that someone else's face-down card is face down", () => {
    const card: BoardCard = { id: "q17", name: "Foretell", face_down: true, face_down_kind: "foretell" };
    render(<CardDetail card={card} />);
    expect(screen.getByText("Foretold")).toBeTruthy();
    expect(screen.queryByText(/only you/)).toBeNull();
  });

  it("is the board's current rules where the server kept them", () => {
    const card: BoardCard = { id: "p21", name: "Sol Ring", types: ["Artifact"], modified: true, rules: ["Flying", "{T}: Add {C}{C}."] };
    render(<CardDetail card={card} info={SOL_RING} />);
    expect(screen.getByText("Current rules (modified)")).toBeTruthy();
    expect(screen.getByText("Flying")).toBeTruthy();
    expect(screen.getByText(/Granted:/).textContent).toContain("flying");
  });
});
