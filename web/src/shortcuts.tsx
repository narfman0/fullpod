import { useEffect, useRef } from "react";
import type { DecisionKind, DecisionOption, DecisionRequest } from "./types";

/**
 * Keyboard shortcuts for desktop play (docs/board-ui.md "Keyboard"). The keys
 * follow Arena where the board has the same control: Space is the pass /
 * OK button, Z undoes, Esc backs out. Everything routes through the same
 * `answer()` the buttons use, so a key can never do what a tap couldn't.
 */

/** What a key does, as data — the view executes it. */
export type ShortcutAction =
  | { type: "answer"; id: string }
  | { type: "clear-selection" }
  /** Close an open card tap-menu, and nothing else (Esc, while it is open). */
  | { type: "close-menu" }
  | { type: "pay-mana" }
  | { type: "toggle-full-control" }
  | { type: "undo" }
  | { type: "toggle-help" }
  /** That seat's board up close; `peek` while the key is held (the hook turns its release into a plain focus, for an arrow, or a return to the table). */
  | { type: "focus"; player: string; peek?: "key" }
  | { type: "unfocus" };

export interface ShortcutState {
  pending: DecisionRequest | null;
  kind: DecisionKind | string;
  /** Milliseconds since the pending decision arrived. */
  pendingAge: number;
  /** Attackers picked so far (attackers), blocks assigned (blockers). */
  selection: string[];
  /** mana: the sources picked so far. */
  manaSelection: string[];
  blocks: [string, string][];
  /** blockers: an attacker has too few blockers (menace) — the declaration is held. */
  blocksHeld?: boolean;
  pendingBlocker: string | null;
  /** The options `1`–`9` answer with, in the order they are shown: a button
   *  panel's, or an open card tap-menu's. Empty for on-board kinds with no menu. */
  panelOptions: DecisionOption[];
  /** A card's tap-menu is open: Esc closes it before it means anything else. */
  menuOpen: boolean;
  undoAvailable: boolean;
  /** The opponents in ring order (left, far, right — `Board.ringOrder`), and you, by seat id (`seats.ts`). */
  ring: string[];
  you: string | null;
  /** The seat focused up close, if any (its seat id). */
  focus: string | null;
}

/** A held or double-tapped Space must not answer a decision that arrived under it. */
export const SPACE_GRACE_MS = 300;
/** An arrow released within this is a tap (the seat stays focused); held longer, a peek that closes on release. */
export const PEEK_TAP_MS = 250;

/** The seat Shift+[1-9] peeks at: the Nth opponent tile, left to right in the
 *  ring (`Board.ringOrder`) — the numbering a table has anyway ("seat 2"),
 *  and the one key that names a seat with more than three at the table. */
export function seatForDigit(code: string, ring: string[]): string | null {
  const m = /^Digit([1-9])$/.exec(code);
  return m ? ring[Number(m[1]) - 1] ?? null : null;
}

/** The seat an arrow points at: the ring's positions on a wide screen
 *  (docs/board-ui.md), so the key literally points at the tile. One
 *  opponent is wherever you point; the far seat only exists with three. */
export function seatForArrow(key: string, ring: string[], you: string | null): string | null {
  switch (key) {
    case "ArrowDown":
      return you;
    case "ArrowLeft":
      return ring[0] ?? null;
    case "ArrowRight":
      return ring[ring.length - 1] ?? null;
    case "ArrowUp":
      return ring.length === 1 ? ring[0] : ring.length >= 3 ? ring[1] : null;
  }
  return null;
}

/** Kinds where Space means "pass / decline / nothing to add". */
const SPACE_PASSES: ReadonlySet<string> = new Set(["priority", "attackers", "blockers", "confirm", "mana"]);

export function shortcutFor(e: Pick<KeyboardEvent, "key" | "code" | "repeat" | "shiftKey" | "ctrlKey" | "metaKey" | "altKey">, s: ShortcutState): ShortcutAction | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  // Shift+[1-9]: peek at that opponent's board while it is held. Read off
  // `code`, because the shifted key is "!" and not "1", and kept clear of the
  // bare digits (the panel's buttons) and of the hand fan's arrows.
  if (e.shiftKey && /^Digit[1-9]$/.test(e.code)) {
    if (e.repeat) return null;
    const player = seatForDigit(e.code, s.ring);
    // A seat already up close is left as it is: a momentary reveal has
    // nothing to add, and its release must not close what a tap opened.
    return player && s.focus !== player ? { type: "focus", player, peek: "key" } : null;
  }
  const key = e.key;
  if (key === "?") return { type: "toggle-help" };
  if (key === "f" || key === "F") return { type: "toggle-full-control" };
  if (key === "u" || key === "U" || key === "z" || key === "Z") return s.undoAvailable ? { type: "undo" } : null;
  if (key.startsWith("Arrow")) {
    if (e.repeat) return null;
    const player = seatForArrow(key, s.ring, s.you);
    if (!player) return null;
    // The arrow of the seat already up close is "← Table".
    return s.focus === player ? { type: "unfocus" } : { type: "focus", player, peek: "key" };
  }
  const p = s.pending;
  if (!p) return key === "Escape" && s.focus ? { type: "unfocus" } : null;
  const pass = p.options.find((o) => o.id === "no");

  if (key === " ") {
    // An open menu has the focus: Space is the focused item's own key there,
    // and passing the window out from under it would be a nasty surprise.
    if (s.menuOpen) return null;
    if (e.repeat || s.pendingAge < SPACE_GRACE_MS || !SPACE_PASSES.has(s.kind)) return null;
    if (s.kind === "attackers" && s.selection.length) return { type: "answer", id: `atk:${s.selection.join(",")}` };
    if (s.kind === "blockers" && s.blocks.length && s.blocksHeld) return null;
    if (s.kind === "blockers" && s.blocks.length) return { type: "answer", id: `blk:${s.blocks.map(([b, a]) => `${b}:${a}`).join(",")}` };
    // Space pays with the sources picked; with none picked it is not a Cancel.
    if (s.kind === "mana") return s.manaSelection.length ? { type: "pay-mana" } : null;
    // A labelled two-way question (Food / Treasure) has no "pass" side; a plain
    // No, or the lone Pass of an empty priority window, does.
    if (s.kind === "confirm" && pass?.label !== "No" && pass?.label !== "Pass") return null;
    return pass ? { type: "answer", id: "no" } : null;
  }
  if (key === "Escape") {
    // An open card menu is the top thing to back out of — and the only
    // thing: the targets or mana sources picked under it stay picked.
    if (s.menuOpen) return { type: "close-menu" };
    if (s.kind === "mana" && s.manaSelection.length) return { type: "clear-selection" };
    if ((s.kind === "target" || s.kind === "mana") && pass) return { type: "answer", id: "no" };
    if (s.kind === "attackers" && s.selection.length) return { type: "clear-selection" };
    if (s.kind === "blockers" && (s.blocks.length || s.pendingBlocker)) return { type: "clear-selection" };
    // With nothing of the decision to back out of, Esc backs out of a focused seat.
    return s.focus ? { type: "unfocus" } : null;
  }
  if (/^[1-9]$/.test(key)) {
    const o = s.panelOptions[Number(key) - 1];
    return o ? { type: "answer", id: o.id } : null;
  }
  return null;
}

/** True when a key press belongs to something else: a text field, or an open sheet (which takes Esc itself). */
export function keyboardBusy(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  const tag = el?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el?.isContentEditable) return true;
  return document.querySelector(".sheet-backdrop") !== null;
}

export function useShortcuts(enabled: boolean, state: () => ShortcutState, run: (a: ShortcutAction) => void) {
  // The key being held for a peek, by `code` — Shift+1 comes up as "!" or "1"
  // depending on when Shift was let go, and `code` is the same either way. A
  // ref, not effect-local: `state` and `run` change with the board, and a
  // board can arrive mid-hold.
  const held = useRef<{ code: string; player: string; at: number; tapFocuses: boolean } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (keyboardBusy(e.target)) return;
      const action = shortcutFor(e, state());
      if (!action) return;
      e.preventDefault();
      // An arrow tapped rather than held focuses the seat, like tapping its
      // tile; a two-key chord is never a tap, so Shift+digit always comes back.
      if (action.type === "focus" && action.peek) held.current = { code: e.code, player: action.player, at: performance.now(), tapFocuses: !e.shiftKey };
      else if (action.type === "unfocus") held.current = null;
      run(action);
    };
    // Releasing the arrow: a tap leaves the seat focused, like tapping its
    // tile; a hold was a peek and the release is "← Table".
    const onKeyUp = (e: KeyboardEvent) => {
      const h = held.current;
      if (!h || e.code !== h.code) return;
      held.current = null;
      run(h.tapFocuses && performance.now() - h.at < PEEK_TAP_MS ? { type: "focus", player: h.player } : { type: "unfocus" });
    };
    // Alt-tab mid-hold: the keyup never comes, so the peek must not stick.
    const onBlur = () => {
      if (!held.current) return;
      held.current = null;
      run({ type: "unfocus" });
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [enabled, state, run]);
}

const ROWS: [string, string][] = [
  ["Space", "Pass priority · no attacks / no blocks · declare the attackers or blocks you picked · pay with the mana sources you picked · No to a plain yes/no"],
  ["Esc", "Close an open card menu · cancel a target or mana prompt · clear picked attackers / blocks / mana sources"],
  ["1 – 9", "The Nth button when a question is shown as buttons, or in a card's tap-menu"],
  ["Shift + 1 – 9", "Hold to peek at that opponent's board — 1 is the leftmost seat tile — and release to come back"],
  ["← ↑ → ↓", "Hold to peek at that seat's board — the left, far or right opponent, ↓ your own — and release to come back. A tap opens it like tapping the tile; the same arrow again, or Esc, is ← Table"],
  ["U / Z", "Undo to the start of this turn"],
  ["F", "Full control ↔ smart stops"],
  ["?", "This sheet"],
];

export function ShortcutsSheet({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => (e.key === "Escape" || e.key === "?") && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet keys-sheet" onClick={(e) => e.stopPropagation()}>
        <h3>Keyboard</h3>
        <table className="keys">
          <tbody>
            {ROWS.map(([k, what]) => (
              <tr key={k}>
                <td><kbd>{k}</kbd></td>
                <td>{what}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted">Keys work while the game waits on you and nothing else has focus. Space ignores a decision that arrived in the last {SPACE_GRACE_MS} ms, so a held key can't answer the next prompt.</p>
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
