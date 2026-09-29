// A seat is an id ("You", "P2", "AI-1" — the stream's seat id), never the
// name a person reads (docs/board-ui.md "Seats are ids"). The board names a
// player by label; the server puts the seat id beside it (`seat`, from
// `seat_loop.emit_board`), and everything that has to tell one seat from
// another — the ring's keys, focus, a zone viewer, a target, a defender, a
// mat, commander damage, the keyboard's ring — keys on `seatKey`.
import type { BoardPlayer, GameEvent } from "./types";

/** The joins from what a record names a player by to its seat id. */
export interface SeatIds {
  /** Engine username -> seat id (`seat_users` on game.created / game.resumed;
   *  for an older record, through its `display` and `seat_labels`). The
   *  engine's own keys — `damage_dealt` — are usernames. */
  ofUser: Record<string, string>;
  /** Label -> seat id (`seat_labels` inverted; the first seat keeps a label
   *  two seats share). Only for what carries no `seat` of its own: an older
   *  record's board and options. */
  ofLabel: Record<string, string>;
}

/** The seat ids a record gives, merged over game.created and every
 *  game.resumed (a resume gets new engine usernames for the same seats). */
export function seatIds(events: GameEvent[]): SeatIds {
  const ofUser: Record<string, string> = {};
  const ofLabel: Record<string, string> = {};
  for (const e of events) {
    if (e.type !== "game.created" && e.type !== "game.resumed") continue;
    const labels = (e.data.seat_labels as Record<string, string> | undefined) ?? {};
    for (const [seat, label] of Object.entries(labels)) if (!(label in ofLabel)) ofLabel[label] = seat;
    const users = e.data.seat_users as Record<string, string> | undefined;
    if (users) for (const [seat, user] of Object.entries(users)) ofUser[user] = seat;
    else
      for (const [user, label] of Object.entries((e.data.display as Record<string, string> | undefined) ?? {}))
        if (ofLabel[label] && !(user in ofUser)) ofUser[user] = ofLabel[label];
  }
  return { ofUser, ofLabel };
}

/** A board player's identity. After `seatedBoard` every player has a `seat`;
 *  the name is only the last resort for a board that never went through it. */
export function seatKey(p: BoardPlayer): string {
  return p.seat ?? p.name;
}

/** The board with a distinct `seat` on every player. A board from the server
 *  carries its own; an older record's board has only labels, so a player
 *  gets the seat its label belongs to, and a second player with the same
 *  label — two seats a record named alike (report fe89b4428f) — a key of
 *  its own, so it is still a second seat on the table. */
export function seatedBoard(board: BoardPlayer[] | null, ids: SeatIds): BoardPlayer[] | null {
  if (!board) return null;
  if (board.every((p) => p.seat)) return board;
  const taken = new Set<string>();
  return board.map((p) => {
    const base = p.seat ?? ids.ofLabel[p.name] ?? p.name;
    let seat = base;
    for (let n = 2; taken.has(seat); n++) seat = `${base}#${n}`;
    taken.add(seat);
    return seat === p.seat ? p : { ...p, seat };
  });
}
