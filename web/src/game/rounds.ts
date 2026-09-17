import type { GameEvent } from "../types";

/** The line every turn opens with: "— Turn N (Player) —" (engine_record.py
 *  `turn_change`; turn 1's is held until the starting player is known). */
export const TURN_LINE = /^— Turn (\d+) \(([^)]*)\) —/;

/**
 * Rounds, counted from the event stream: the engine's turn number counts
 * every player's turn, so "T7" at a four-player table is the second time
 * round and means nothing to a Commander player. Round 1 starts at the
 * first turn; a new round starts when a turn begins for a player who has
 * already had one in the current round — so a table that loses a player
 * keeps counting, and a duel's rounds are what a duel calls turns. Turns
 * are keyed by number, the last line for a number winning, so an undo
 * (the engine announces the turn again) doesn't count twice. `end` bounds
 * the scan (the replay asks for the round at a stop).
 */
export function roundAt(events: GameEvent[], end: number = events.length): number {
  const players = new Map<number, string>();
  for (let i = 0; i < end && i < events.length; i++) {
    const e = events[i];
    if (e.type !== "engine.message") continue;
    const m = TURN_LINE.exec(String(e.data.text ?? ""));
    if (m) players.set(Number(m[1]), m[2]);
  }
  let round = 0;
  const seen = new Set<string>();
  for (const turn of [...players.keys()].sort((a, b) => a - b)) {
    const who = players.get(turn)!;
    if (round === 0 || seen.has(who)) {
      round++;
      seen.clear();
    }
    seen.add(who);
  }
  return round;
}
