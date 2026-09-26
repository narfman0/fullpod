import type { BoardCard } from "./types/board";

/** How a creature's current power/toughness differs from its printed pair
 *  (`base_power`/`base_toughness`, engine ≥ pin/2026-09-26b), or null when
 *  the engine sent no pair or it matches. `tone` is what the board colours:
 *  "up" when nothing went down, "down" when nothing went up, "mixed" for a
 *  power up and a toughness down or a pair that isn't a number (a printed
 *  "*"). Born from two reports of rules-correct numbers read as bugs (a
 *  Seeker of Skybreak at 1/2 under Gravitational Shift): the number alone
 *  had nothing to say it wasn't printed. */
export function ptChange(card: BoardCard): { printed: string; tone: "up" | "down" | "mixed" } | null {
  if (card.base_power === undefined || card.base_toughness === undefined) return null;
  if (card.power === undefined || card.toughness === undefined) return null;
  if (card.base_power === card.power && card.base_toughness === card.toughness) return null;
  const printed = `${card.base_power}/${card.base_toughness}`;
  const dp = delta(card.power, card.base_power);
  const dt = delta(card.toughness, card.base_toughness);
  if (dp === null || dt === null) return { printed, tone: "mixed" };
  if (dp >= 0 && dt >= 0) return { printed, tone: "up" };
  if (dp <= 0 && dt <= 0) return { printed, tone: "down" };
  return { printed, tone: "mixed" };
}

function delta(now: string, printed: string): number | null {
  const a = Number(now);
  const b = Number(printed);
  return Number.isFinite(a) && Number.isFinite(b) && now.trim() !== "" && printed.trim() !== "" ? a - b : null;
}
