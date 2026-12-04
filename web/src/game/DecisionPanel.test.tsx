import { render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MentionContext } from "../LogText";
import type { DecisionRequest } from "../types";
import { ButtonPanel } from "./DecisionPanel";
import { useDecision } from "./useDecision";

// #94: `ButtonPanel` is never given a target today (every target is the
// on-board bar, `useDecision` ON_BOARD) — GameView.test.tsx covers the bar.
// The panel still says a refusal as one if a target ever reaches it.
const REASON = "Ground Seal: Cards in graveyards can't be the targets of spells or abilities.";
const mentionCtx: MentionContext = { card: () => undefined, ensure: async () => null, byUid: () => undefined, open: () => {} };

function panel(pending: DecisionRequest) {
  const d = renderHook(() =>
    useDecision({ pending, board: [], seatOfLabel: {}, cards: new Map(), byId: new Map(), deckCards: [], stackItems: [], highlight: new Set(), sendDecision: () => {} }),
  ).result.current;
  return render(<ButtonPanel d={d} pending={pending} ctx="" mentionCtx={mentionCtx} sendError={null} />);
}

const target = (note?: string) =>
  ({ request_id: "r1", kind: "target", message: "Select up to one instant or sorcery card from your graveyard", options: [{ id: "idx:0", label: "Lidless Gaze" }, { id: "no", label: "Pass / decline" }], ...(note ? { note } : {}) }) as DecisionRequest;

describe("ButtonPanel on a refused target", () => {
  it("says the pick was refused, and why, as a status above the question", () => {
    panel(target(REASON));
    const said = screen.getByRole("status");
    expect(said).toHaveTextContent(`That target was refused — ${REASON}`);
    expect(said.compareDocumentPosition(document.querySelector(".decision-message")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("says nothing when there is no note", () => {
    panel(target());
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("button", { name: "Lidless Gaze" })).toBeInTheDocument();
  });
});

// #101: venture's fork offers two room names; each carries its room's text.
describe("ButtonPanel on a dungeon's room choice", () => {
  it("says under each room what entering it does, without saying the name twice", () => {
    panel({
      request_id: "r2",
      kind: "confirm",
      message: "Choose which room of Undercity to go to",
      options: [
        { id: "yes", label: "Forge", detail: "Forge — When you enter this room, put two +1/+1 counters on target creature." },
        { id: "no", label: "Lost Well", detail: "Lost Well — When you enter this room, scry 2." },
      ],
    } as DecisionRequest);
    expect(screen.getByRole("button", { name: /^Forge/ })).toHaveTextContent("ForgeWhen you enter this room, put two +1/+1 counters on target creature.");
    expect(screen.getByRole("button", { name: /^Lost Well/ })).toHaveTextContent("Lost WellWhen you enter this room, scry 2.");
  });
});
