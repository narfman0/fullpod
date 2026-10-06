// Face-down cards (docs/board-ui.md "Face-down cards", #83). The engine names
// a face-down card "<Kind>: <name>" for its controller and "<Kind>" for
// everyone else; the server adds `printed_name` (the card it is) and
// `face_down_kind` to the controller's copy and never sends either name to
// anyone else.
import type { BoardCard } from "./types";

/** The name to read a card by in the card index: the printed card a
 *  face-down card of yours is, else its board name. */
export function printedName(card: Pick<BoardCard, "name" | "printed_name">): string {
  return card.printed_name ?? card.name;
}

const KIND_LABEL: Record<string, string> = {
  foretell: "Foretold",
  morph: "Face down (morph)",
  manifest: "Manifested",
  cloak: "Cloaked",
  disguise: "Face down (disguise)",
  "face down": "Face down",
};

/** What the reader says about a face-down card: how it is face down, and —
 *  on your own, which the board names — that the table can't see what it is.
 *  A finished game's record shows every seat, so it says "its controller". */
export function faceDownNote(card: BoardCard, record = false): string | undefined {
  if (!card.face_down && !card.face_down_kind) return undefined;
  const label = (card.face_down_kind && KIND_LABEL[card.face_down_kind]) ?? (card.face_down_kind ? `Face down (${card.face_down_kind})` : "Face down");
  if (!card.printed_name) return label;
  return `${label} — ${record ? "only its controller could see this" : "only you can see this"}`;
}
