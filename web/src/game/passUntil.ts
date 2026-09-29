// What each "Pass until…" hold holds for and where it stops, in one place so
// the Pass all button, the held Pass menu, the waiting bar and the log say
// the same thing (docs/board-ui.md "Pass all", "Hold Pass").
import type { PassUntilKind } from "../types";

/** The hold's own reason, word for word the driver's
 *  `bridge_protocol.PASS_UNTIL_REASON`: the log labels each held pass
 *  `Pass — <reason>` and the waiting bar reads it back off the stream. Not
 *  on the API surface, so it is mirrored here; change both together. */
export const PASS_UNTIL_REASON: Record<PassUntilKind, string> = {
  my_turn: "holding for your turn",
  prev_end_step: "holding for the previous seat's end step",
  stack_resolves: "holding for the stack to resolve",
};

/** Where each hold stops short of its window (`PassUntil.covers` /
 *  `responded` / `attackers_on_you`): an attack on you ends the two turn
 *  holds, the end-step hold is over once your turn comes, and the stack hold
 *  ends at a response — a spell cast or an ability activated — while it
 *  passes on through the triggers that resolving adds. */
export const PASS_UNTIL_STOPS: Record<PassUntilKind, string> = {
  my_turn: "stops early if you're attacked",
  prev_end_step: "stops early at your turn or if you're attacked",
  stack_resolves: "stops early if someone responds",
};

/** A hold never answers anything but plain priority. */
const STILL_ASKED = "Blocks, targets and choices are still asked.";

/** The hover text for a hold: what it holds for, where it stops. */
export function passUntilTitle(kind: PassUntilKind): string {
  return `Pass — ${PASS_UNTIL_REASON[kind]}; ${PASS_UNTIL_STOPS[kind]}. ${STILL_ASKED}`;
}

/** The same hover text for a hold known only by its logged reason (the
 *  waiting bar's `holding`); undefined for a reason this client doesn't know. */
export function passUntilTitleFor(reason: string): string | undefined {
  const kind = (Object.keys(PASS_UNTIL_REASON) as PassUntilKind[]).find((k) => PASS_UNTIL_REASON[k] === reason);
  return kind && passUntilTitle(kind);
}
