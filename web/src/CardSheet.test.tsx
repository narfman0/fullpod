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

  it("is the board's current rules where the server kept them", () => {
    const card: BoardCard = { id: "p21", name: "Sol Ring", types: ["Artifact"], modified: true, rules: ["Flying", "{T}: Add {C}{C}."] };
    render(<CardDetail card={card} info={SOL_RING} />);
    expect(screen.getByText("Current rules (modified)")).toBeTruthy();
    expect(screen.getByText("Flying")).toBeTruthy();
    expect(screen.getByText(/Granted:/).textContent).toContain("flying");
  });
});
