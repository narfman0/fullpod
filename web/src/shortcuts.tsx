import { useEffect } from "react";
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
  | { type: "toggle-log" }
  | { type: "toggle-full-control" }
  | { type: "undo" }
  | { type: "toggle-help" };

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
}

/** A held or double-tapped Space must not answer a decision that arrived under it. */
export const SPACE_GRACE_MS = 300;

/** Kinds where Space means "pass / decline / nothing to add". */
const SPACE_PASSES: ReadonlySet<string> = new Set(["priority", "attackers", "blockers", "confirm", "mana"]);

export function shortcutFor(e: Pick<KeyboardEvent, "key" | "repeat" | "ctrlKey" | "metaKey" | "altKey">, s: ShortcutState): ShortcutAction | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  const key = e.key;
  if (key === "?") return { type: "toggle-help" };
  if (key === "l" || key === "L") return { type: "toggle-log" };
  if (key === "f" || key === "F") return { type: "toggle-full-control" };
  if (key === "u" || key === "U" || key === "z" || key === "Z") return s.undoAvailable ? { type: "undo" } : null;
  const p = s.pending;
  if (!p) return null;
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
    return null;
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
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (keyboardBusy(e.target)) return;
      const action = shortcutFor(e, state());
      if (!action) return;
      e.preventDefault();
      run(action);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, state, run]);
}

const ROWS: [string, string][] = [
  ["Space", "Pass priority · no attacks / no blocks · declare the attackers or blocks you picked · pay with the mana sources you picked · No to a plain yes/no"],
  ["Esc", "Cancel a target or mana prompt · clear picked attackers / blocks / mana sources"],
  ["1 – 9", "The Nth button when a question is shown as buttons"],
  ["U / Z", "Undo to the start of this turn"],
  ["L", "Show / hide the game log"],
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
