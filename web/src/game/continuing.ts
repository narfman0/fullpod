// When a zone sheet stays open across a several-targets prompt's rounds
// (docs/board-ui.md "Several targets": the zone sheet stays open).
import type { Continuing, ZoneKey } from "../Board";
import { seatKey } from "../seats";
import type { BoardPlayer, DecisionRequest } from "../types";

const SHEET_ZONES: ReadonlySet<string> = new Set<ZoneKey>(["graveyard", "exile", "hand"]);

/** XMage's prompt for a target whose maximum isn't one ("Select cards from
 *  your graveyard (selected 1 of 4)"; `TargetImpl.getMessage`). A one-card
 *  target reads "Select a card…" or "Select up to one card…". */
const SEVERAL = /\(selected \d+/;

/**
 * The several-targets prompt a zone sheet answers across rounds, or null.
 * It is one when the pending decision is a `target` (not a divide, which
 * the action bar walks) picking from a graveyard, exile or hand — not a
 * library search (`hidden`), which has its own panel — every offered card
 * sits in one seat's zone, and it asks for several: a pick is already
 * `chosen`, or the message says "(selected N". The engine's `done_text`
 * alone is not that: it sends "Done" whenever the picks meet the minimum,
 * which a one-card "up to one" target does before its first pick.
 * `onFinish` answers the prompt's `no` (Cancel, or Done once something is
 * picked); absent when the prompt can't be declined.
 */
export function continuingFor(pending: DecisionRequest | null, board: BoardPlayer[] | null, onFinish?: () => void): Continuing | null {
  if (!pending || pending.kind !== "target" || pending.divide) return null;
  const zone = pending.search_zone;
  if (!zone || !SHEET_ZONES.has(zone)) return null;
  const chosen = pending.chosen?.length ?? 0;
  if (!chosen && !SEVERAL.test(pending.message)) return null;
  const ids = new Set(pending.options.map((o) => o.ref?.card).filter((id): id is string => !!id));
  const key = zone as ZoneKey;
  const owners = (board ?? []).filter((p) => (p[key] ?? []).some((c) => c.id && ids.has(c.id)));
  if (owners.length !== 1) return null;
  return {
    seat: seatKey(owners[0]),
    zone: key,
    chosen,
    finish: onFinish ? { label: chosen && pending.done_text ? pending.done_text : "Cancel", onClick: onFinish } : undefined,
  };
}
