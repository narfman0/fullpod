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
  | { type: "pay-mana" }
  | { type: "toggle-full-control" }
  | { type: "undo" }
  | { type: "toggle-help" }
  /** That seat's board up close; `peek` while the arrow is held (the hook turns its release into a plain focus or a return to the table). */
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
  pendingBlocker: string | null;
  /** The options a button panel shows, in order (`1`–`9`). Empty for on-board kinds. */
  panelOptions: DecisionOption[];
  undoAvailable: boolean;
  /** The opponents in ring order (left, far, right), and you. */
  ring: string[];
  you: string | null;
  /** The seat focused up close, if any. */
  focus: string | null;
}

/** A held or double-tapped Space must not answer a decision that arrived under it. */
export const SPACE_GRACE_MS = 300;
/** An arrow released within this is a tap (the seat stays focused); held longer, a peek that closes on release. */
export const PEEK_TAP_MS = 250;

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

export function shortcutFor(e: Pick<KeyboardEvent, "key" | "repeat" | "ctrlKey" | "metaKey" | "altKey">, s: ShortcutState): ShortcutAction | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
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
    if (e.repeat || s.pendingAge < SPACE_GRACE_MS || !SPACE_PASSES.has(s.kind)) return null;
    if (s.kind === "attackers" && s.selection.length) return { type: "answer", id: `atk:${s.selection.join(",")}` };
    if (s.kind === "blockers" && s.blocks.length) return { type: "answer", id: `blk:${s.blocks.map(([b, a]) => `${b}:${a}`).join(",")}` };
    // Space pays with the sources picked; with none picked it is not a Cancel.
    if (s.kind === "mana") return s.manaSelection.length ? { type: "pay-mana" } : null;
    // A labelled two-way question (Food / Treasure) has no "pass" side; a plain
    // No, or the lone Pass of an empty priority window, does.
    if (s.kind === "confirm" && pass?.label !== "No" && pass?.label !== "Pass") return null;
    return pass ? { type: "answer", id: "no" } : null;
  }
  if (key === "Escape") {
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
  // The arrow being held for a peek. A ref, not effect-local: `state` and
  // `run` change with the board, and a board can arrive mid-hold.
  const held = useRef<{ key: string; player: string; at: number } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (keyboardBusy(e.target)) return;
      const action = shortcutFor(e, state());
      if (!action) return;
      e.preventDefault();
      if (action.type === "focus" && action.peek) held.current = { key: e.key, player: action.player, at: performance.now() };
      else if (action.type === "unfocus") held.current = null;
      run(action);
    };
    // Releasing the arrow: a tap leaves the seat focused, like tapping its
    // tile; a hold was a peek and the release is "← Table".
    const onKeyUp = (e: KeyboardEvent) => {
      const h = held.current;
      if (!h || e.key !== h.key) return;
      held.current = null;
      run(performance.now() - h.at < PEEK_TAP_MS ? { type: "focus", player: h.player } : { type: "unfocus" });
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
  ["Esc", "Cancel a target or mana prompt · clear picked attackers / blocks / mana sources"],
  ["1 – 9", "The Nth button when a question is shown as buttons"],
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
