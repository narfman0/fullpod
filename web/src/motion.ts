import { seatKey } from "./seats";
import type { BoardPlayer } from "./types";

/**
 * Board motion, driven by events: a `board.state` carries `moves` (cards that
 * changed zone since the last board), and this module
 * renders each as a ghost of the card flying from where it was to where it
 * is. Nothing here reads or diffs board state — it only needs the DOM before
 * and after React applied the new board.
 *
 * Fast and non-blocking: ~180 ms, Web Animations API, ghosts in an overlay
 * that ignores pointer events. If a burst arrives faster than that, the
 * previous ghosts are dropped and the board simply is where it is now.
 */
export interface Move {
  id: string;
  name: string;
  from?: string | null;
  from_player?: string | null;
  from_id?: string | null;
  to?: string | null;
  to_player?: string | null;
}

export const MOVE_MS = 180;
const EASE = "cubic-bezier(0.2, 0.7, 0.2, 1)";

/** Anchor keys the board marks with data attributes:
 *  card:<id> (any rendered card), more:<zone>:<player> (a row's "+N" marker —
 *  where a card cut by it is), zone:<zone>:<player> (piles, hand, stack,
 *  battlefield), seat:<player> (the seat header — the fallback for anything
 *  a player controls that has no visible zone, e.g. their hidden hand). */
export type Rects = Map<string, DOMRect>;

export function captureRects(root: HTMLElement | null): Rects {
  const out: Rects = new Map();
  if (!root) return out;
  for (const el of root.querySelectorAll<HTMLElement>("[data-id],[data-more],[data-zone],[data-seat],[data-seat-id]")) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    if (el.dataset.id) out.set(`card:${el.dataset.id}`, r);
    if (el.dataset.more) out.set(`more:${el.dataset.more}`, r);
    if (el.dataset.zone) out.set(`zone:${el.dataset.zone}`, r);
    if (el.dataset.seat) out.set(`seat:${el.dataset.seat}`, r);
    if (el.dataset.seatId) out.set(`seat-id:${el.dataset.seatId}`, r);
  }
  return out;
}

function anchor(rects: Rects, id: string | null | undefined, zone: string | null | undefined, player: string | null | undefined): DOMRect | undefined {
  if (id) {
    const r = rects.get(`card:${id}`);
    if (r) return r;
  }
  if (zone && player) {
    // A card the row's cap hides is behind its "+N"; else the zone itself.
    const r = (id && rects.get(`more:${zone}:${player}`)) || rects.get(`zone:${zone}:${player}`);
    if (r) return r;
  }
  if (zone === "stack") {
    const r = rects.get("zone:stack");
    if (r) return r;
  }
  // Unknown or hidden zone (library, an opponent's hand): the seat itself.
  if (player) return rects.get(`seat:${player}`);
  return undefined;
}

let layer: HTMLDivElement | null = null;
function overlay(): HTMLDivElement {
  if (!layer) {
    layer = document.createElement("div");
    layer.className = "motion-layer";
    layer.setAttribute("aria-hidden", "true");
    document.body.appendChild(layer);
  }
  return layer;
}

/** Play the moves between two board renders. `before` are the rects captured
 *  from the previous render; `after` from the current one. */
export function playMoves(moves: Move[], before: Rects, after: Rects, imageFor: (name: string) => string | undefined): void {
  if (!moves.length) return;
  const host = overlay();
  host.replaceChildren(); // a new burst supersedes ghosts still in flight
  for (const m of moves.slice(0, 12)) {
    const src = anchor(before, m.from_id ?? m.id, m.from, m.from_player);
    const dst = anchor(after, m.id, m.to, m.to_player);
    if (!src || !dst) continue;
    const ghost = document.createElement("div");
    ghost.className = "motion-ghost";
    const img = imageFor(m.name);
    if (img) {
      const el = document.createElement("img");
      el.src = img;
      el.alt = "";
      ghost.appendChild(el);
    } else {
      ghost.textContent = m.name;
    }
    // Size like the destination when it's a card, else like the source (a
    // "+N" marker is neither). A turned card's box is landscape; the ghost
    // is always a portrait card.
    const dstIsMore = !after.has(`card:${m.id}`) && after.get(`more:${m.to}:${m.to_player}`) === dst;
    const box = !dstIsMore && dst.width > 20 && dst.width < 260 ? dst : src;
    const size = box.width > box.height ? { width: box.height, height: box.width } : box;
    Object.assign(ghost.style, {
      position: "fixed",
      left: "0px",
      top: "0px",
      width: `${size.width}px`,
      height: `${size.height}px`,
      transform: `translate(${src.left}px, ${src.top}px)`,
    });
    host.appendChild(ghost);
    const anim = ghost.animate(
      [
        { transform: `translate(${src.left}px, ${src.top}px)`, opacity: 1 },
        { transform: `translate(${dst.left}px, ${dst.top}px)`, opacity: 0.9 },
      ],
      { duration: MOVE_MS, easing: EASE, fill: "forwards" },
    );
    anim.onfinish = () => ghost.remove();
    anim.oncancel = () => ghost.remove();
  }
}

/** Attackers stepping toward the seat they attack: a nudge on the card, not a
 *  ghost — the card stays the tap target. */
export function playAttacks(attackers: { id: string; defending?: string }[], root: HTMLElement | null, rects: Rects): void {
  if (!root) return;
  for (const a of attackers) {
    const el = root.querySelector<HTMLElement>(`[data-id="${CSS.escape(a.id)}"]`);
    if (!el) continue;
    const from = rects.get(`card:${a.id}`);
    // `defending` is a seat id (board.state `combat`, #89).
    const to = a.defending ? rects.get(`seat-id:${a.defending}`) : undefined;
    // Direction: toward the defender if we know where they sit, else "up".
    let dx = 0;
    let dy = -14;
    if (from && to) {
      const vx = to.left + to.width / 2 - (from.left + from.width / 2);
      const vy = to.top + to.height / 2 - (from.top + from.height / 2);
      const len = Math.hypot(vx, vy) || 1;
      dx = (vx / len) * 16;
      dy = (vy / len) * 16;
    }
    // The `translate` property, not `transform`: it applies in screen space, so
    // a tapped attacker (turned by `rotate`) still steps toward the defender.
    el.animate(
      [{ translate: "0 0" }, { translate: `${dx}px ${dy}px` }, { translate: "0 0" }],
      { duration: MOVE_MS * 1.6, easing: EASE },
    );
  }
}

/** Life totals that changed between two boards, for the tick animation, by seat id. */
export function lifeChanges(prev: BoardPlayer[] | null, next: BoardPlayer[] | null): Map<string, number> {
  const out = new Map<string, number>();
  if (!prev || !next) return out;
  const before = new Map(prev.map((p) => [seatKey(p), p.life]));
  for (const p of next) {
    const b = before.get(seatKey(p));
    if (b !== undefined && b !== p.life) out.set(seatKey(p), p.life - b);
  }
  return out;
}
