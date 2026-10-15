import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DeckList } from "./DeckList";

// The seat picker (new-game wizard, pod table) says "loading" while either
// list is out, not "Precons · 0" (#85).
describe("DeckList before its lists arrive", () => {
  it("shows a loading line while a list is null", () => {
    render(<DeckList decks={null} precons={null} onPick={() => {}} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading decks…");
    expect(screen.queryByText(/Precons ·/)).not.toBeInTheDocument();
    expect(screen.queryByText("Random precon")).not.toBeInTheDocument();
  });

  it("counts once both lists came back", () => {
    render(<DeckList decks={[]} precons={[]} onPick={() => {}} />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByText("Precons · 0")).toBeInTheDocument();
    expect(screen.getByText("Random precon")).toBeInTheDocument();
  });
});
