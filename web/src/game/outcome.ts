// The end of a game as the viewer reads it (docs/board-ui.md "Game over"):
// what the popup's headline says, and the setup "Play again" starts from.
// Both are read off the stream, like everything else on the board.
import type { GameSetup, OpponentChoice, SeatChoice } from "../NewGame";
import { DEFAULT_RULES } from "../TableRules";
import type { GameEvent, TableRules, Visibility } from "../types";

/** The host's seat id: the one a "You lost" from the host's own result
 *  (`engine_record.emit_finished_from_host`) is about. */
const HOST_SEAT = "You";

export interface GameOver {
  /** "You won", "<label> won", "Draw", "You lost", or the abort reason. */
  headline: string;
  aborted: boolean;
  /** Whether the viewer's own seat won (false for a spectator). */
  youWon: boolean;
}

/**
 * The outcome from the viewer's seat, or null while the game runs. The
 * winner is `game.finished.winner` (a seat's display label) turned into a
 * seat id and compared with the viewer's own — never a parse of `result`,
 * whose words are the server's. `seat` is null for a spectator.
 */
export function gameOverFrom(
  events: GameEvent[],
  { seat, seatLabel, ofLabel, youName }: { seat: string | null; seatLabel: (seat?: string) => string; ofLabel: Record<string, string>; youName?: string },
): GameOver | null {
  const fin = [...events].reverse().find((e) => e.type === "game.finished");
  if (!fin) return null;
  const result = String(fin.data.result ?? "").trim();
  if (fin.data.aborted) return { headline: result || "Game ended", aborted: true, youWon: false };
  const winner = typeof fin.data.winner === "string" && fin.data.winner ? fin.data.winner : null;
  if (winner) {
    const winnerSeat = ofLabel[winner];
    const youWon = seat !== null && (winnerSeat !== undefined ? winnerSeat === seat : winner === youName);
    return { headline: youWon ? "You won" : `${winner} won`, aborted: false, youWon };
  }
  // No winner named: the host's own result — a draw, the host's seat dead
  // with no winner, or just "Game over". "You lost" is said to the host.
  if (result === "You lost" && seat !== HOST_SEAT) return { headline: `${seatLabel(HOST_SEAT) || "The host"} lost`, aborted: false, youWon: false };
  return { headline: result || "Game over", aborted: false, youWon: false };
}

/**
 * "Play again": the same table, read back from the record — your deck when
 * the board was opened with one (`deckId`), each AI seat's deck when the
 * record names it (a registry deck's `ai_deck_id`, one of your decks'
 * `deck_id`) and who pilots it, the table's visibility and rules. What the
 * record does not name — a precon, a seat dealt at random — comes back as a
 * random precon. `remembered` is the exact setup this tab started the game
 * with, when it did; it wins.
 */
/** The deck a seat's `seat.joined` says it was given by name — one of the
 *  player's decks, a registry deck or a precon — or null for a seat the
 *  driver dealt at random (`random`) or an older record that names none. */
function picked(d: Record<string, unknown> | undefined): SeatChoice | null {
  if (!d || d.random) return null;
  const name = String(d.deck ?? "");
  const id = (k: string) => (typeof d[k] === "string" && d[k] ? (d[k] as string) : null);
  if (id("deck_id")) return { kind: "deck", deck_id: id("deck_id")!, name };
  if (id("ai_deck_id")) return { kind: "ai_deck", deck_id: id("ai_deck_id")!, name };
  if (id("precon_id")) return { kind: "precon", precon_id: id("precon_id")!, name };
  return null;
}

/** The deck of the player's own a seat is playing, as its `seat.joined`
 *  names it (`deck_id`), for a board opened without one: Rejoin and Resume
 *  from History know only the game. Undefined for a precon or registry deck,
 *  and for a guest's seat, whose `seat.joined` names no deck. */
export function seatDeckId(events: GameEvent[], seat: string | null | undefined): string | undefined {
  if (!seat) return undefined;
  const choice = picked(events.find((e) => e.type === "seat.joined" && e.seat === seat)?.data);
  return choice?.kind === "deck" ? choice.deck_id : undefined;
}

export function rematchFrom(events: GameEvent[], { seat, deckId, remembered }: { seat: string | null; deckId?: string; remembered?: GameSetup | null }): Partial<GameSetup> {
  if (remembered) return remembered;
  const created = events.find((e) => e.type === "game.created")?.data ?? {};
  const humans = new Set<string>((created.human_seats as string[] | undefined) ?? [HOST_SEAT]);
  const cpus = new Set<string>((created.cpu_seats as string[] | undefined) ?? []);
  const joined = new Map<string, Record<string, unknown>>();
  for (const e of events) if (e.type === "seat.joined" && e.seat && !joined.has(e.seat)) joined.set(e.seat, e.data);
  const mine = seat ? joined.get(seat) : undefined;
  const setup: Partial<GameSetup> = {
    mode: "single",
    seat: deckId ? { kind: "deck", deck_id: deckId, name: String(mine?.deck ?? "Your deck") } : (picked(mine) ?? { kind: "random" }),
  };
  const opponents: OpponentChoice[] = [];
  for (const p of (created.players as string[] | undefined) ?? []) {
    if (humans.has(p)) continue;
    const d = joined.get(p) ?? {};
    const name = String(d.deck ?? "");
    const cpu = !!d.cpu || cpus.has(p);
    opponents.push({ ...(picked(d) ?? { kind: "random" }), cpu });
  }
  if (opponents.length) setup.opponents = opponents.slice(0, 3);
  const visibility = [...events].reverse().find((e) => (e.type === "game.visibility" || e.type === "game.created") && e.data.visibility)?.data.visibility;
  if (visibility === "public" || visibility === "private") setup.visibility = visibility as Visibility;
  const rules = created.rules as Partial<TableRules> | undefined;
  // An older record names fewer rules: the rest are the wizard's defaults.
  if (rules && typeof rules === "object") setup.rules = { ...DEFAULT_RULES, ...rules };
  return setup;
}
