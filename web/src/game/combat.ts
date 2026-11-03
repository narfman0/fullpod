// Who attacks whom (docs/board-ui.md "Attackers name their defender", #89):
// the current combat's groups ride on board.state (`combat`, server:
// `seat_loop.seated_combat`), each defender already a seat id. Every
// attacker on the table — any seat's, at any window — is marked attacking
// for as long as its group is on the board, and its badge names the seat
// (or the planeswalker / battle) it attacks.
import type { CardMarks } from "../Board";
import type { GameEvent } from "../types";

/** One attacker's defender: the seat attacked (a player, or the controller
 *  of the planeswalker / battle attacked) and what the badge says. */
export interface Attack {
  seat?: string;
  label: string;
}

interface CombatGroup {
  attackers?: { id?: string }[];
  /** The defending seat id. */
  defending?: string;
  /** A planeswalker's or battle's name, when that is what is attacked. */
  defender?: string;
}

/** The attacks a board event's `combat` makes: attacker id -> its defender.
 *  `seatLabel` names a seat id the way the table does. */
export function combatAttacks(ev: GameEvent | null, seatLabel: (seat?: string) => string): Map<string, Attack> {
  const out = new Map<string, Attack>();
  const groups = ev?.data.combat;
  if (!Array.isArray(groups)) return out;
  for (const g of groups as CombatGroup[]) {
    if (!g || typeof g !== "object") continue;
    const seat = g.defending || undefined;
    const who = seat ? seatLabel(seat) : "";
    const label = g.defender ? (who ? `${g.defender} (${who})` : g.defender) : who;
    for (const a of g.attackers ?? []) if (a?.id) out.set(a.id, { seat, label });
  }
  return out;
}

/** The decision's marks with the board's attacks folded in: every attacker
 *  is `attacking`, and `attacks` says at whom. */
export function withAttacks(marks: CardMarks, attacks: Map<string, Attack>): CardMarks {
  if (attacks.size === 0) return marks;
  return { ...marks, attacking: new Set([...marks.attacking, ...attacks.keys()]), attacks };
}
