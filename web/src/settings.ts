import { useSyncExternalStore } from "react";

/**
 * The one place user preferences live. Stored in localStorage under
 * `fullpod.settings` (per browser, per-viewer conveniences — nothing here is
 * game state). Read through `useSettings()` so every screen re-renders on a
 * change; written through `updateSettings()`.
 */
export type MotionSetting = "system" | "on" | "off";
/** How far a tapped card turns: a tilt (8°), 45°, or the paper quarter turn. */
export type TapSetting = "tilt" | "45" | "90";
export const TAP_SETTINGS: TapSetting[] = ["tilt", "45", "90"];

export interface Settings {
  /** Board motion: System follows prefers-reduced-motion; Off is a real off. */
  motion: MotionSetting;
  /** Card size multiplier on the board and in hand (0.75–3). */
  cardScale: number;
  /** On top of cardScale, one each for the hand, my battlefield (and the
   *  focus view) and the opponents' ring tiles (0.5–2). */
  handScale: number;
  boardScale: number;
  ringScale: number;
  /** How far a tapped card turns on the board. */
  tap: TapSetting;
  /** Ask at every priority window (true) or only at the smart stops. */
  fullControl: boolean;
  /** Opponents' playmats show (their choice); off = the plain felt for them. */
  showMats: boolean;
  /** The game log is open (beside the table; under it on a phone). */
  logOpen: boolean;
  /** The table's chat is open (under the log; a drawer on a phone). */
  chatOpen: boolean;
  /** Where the stack panel was dragged to (viewport px, its top-left), or
   *  null for its home spot at the top-right of the table. */
  stackPos: { x: number; y: number } | null;
}

const KEY = "fullpod.settings";
const LEGACY_SCALE = "fullpod.cardScale"; // pre-settings slider, migrated once

function defaults(): Settings {
  const wide = typeof window !== "undefined" && window.matchMedia("(min-width: 761px) and (min-height: 521px)").matches;
  return {
    motion: "system",
    // 2× on a screen that is wide *and* tall enough (the phone sizes were
    // tuned for 390px); a landscape phone is wide but not tall, and at 2× my
    // board overflowed its column there.
    cardScale: wide ? 2 : 1,
    handScale: 1,
    boardScale: 1,
    ringScale: 1,
    tap: "90",
    fullControl: false,
    showMats: true,
    // The log and the chat start open where there is room for them beside
    // the table; on a phone both are drawers you pull up.
    logOpen: wide,
    chatOpen: wide,
    stackPos: null,
  };
}

function load(): Settings {
  const base = defaults();
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) {
      const saved = JSON.parse(raw) as Partial<Settings>;
      const s = { ...base, ...saved };
      s.cardScale = Math.min(3, Math.max(0.75, Number(s.cardScale) || base.cardScale));
      for (const k of ["handScale", "boardScale", "ringScale"] as const) s[k] = Math.min(2, Math.max(0.5, Number(s[k]) || 1));
      // `showLog` (until 2026-09-17) only ever mattered on a phone, where the
      // log started closed; the desktop always showed it. Keep that.
      if (typeof s.logOpen !== "boolean") s.logOpen = base.logOpen;
      if (typeof s.chatOpen !== "boolean") s.chatOpen = base.chatOpen;
      if (typeof s.showMats !== "boolean") s.showMats = true;
      if (!["system", "on", "off"].includes(s.motion)) s.motion = "system";
      if (!TAP_SETTINGS.includes(s.tap)) s.tap = base.tap;
      const pos = saved.stackPos;
      s.stackPos = pos && Number.isFinite(pos.x) && Number.isFinite(pos.y) ? { x: pos.x, y: pos.y } : null;
      return s;
    }
    const legacy = localStorage.getItem(LEGACY_SCALE);
    if (legacy) return { ...base, cardScale: Math.min(3, Math.max(0.75, Number(legacy) || base.cardScale)) };
  } catch {
    /* private mode / blocked storage: defaults */
  }
  return base;
}

let current: Settings = load();
const listeners = new Set<() => void>();

export function getSettings(): Settings {
  return current;
}

export function updateSettings(patch: Partial<Settings>): void {
  current = { ...current, ...patch };
  try {
    localStorage.setItem(KEY, JSON.stringify(current));
    localStorage.removeItem(LEGACY_SCALE);
  } catch {
    /* ignore */
  }
  for (const l of listeners) l();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useSettings(): Settings {
  return useSyncExternalStore(subscribe, getSettings, getSettings);
}

const REDUCED = "(prefers-reduced-motion: reduce)";

/** Whether motion should play right now: the setting, with System resolved
 *  against the OS preference. Reduced-motion is a real off, not a slower on. */
export function motionEnabled(s: Settings = current): boolean {
  if (s.motion === "on") return true;
  if (s.motion === "off") return false;
  try {
    return !window.matchMedia(REDUCED).matches;
  } catch {
    return true;
  }
}

/** Re-render on OS reduced-motion changes while the setting is System. */
export function useMotionEnabled(): boolean {
  const s = useSettings();
  const sys = useSyncExternalStore(
    (cb) => {
      try {
        const mq = window.matchMedia(REDUCED);
        mq.addEventListener("change", cb);
        return () => mq.removeEventListener("change", cb);
      } catch {
        return () => {};
      }
    },
    () => {
      try {
        return window.matchMedia(REDUCED).matches;
      } catch {
        return false;
      }
    },
    () => false,
  );
  return s.motion === "on" ? true : s.motion === "off" ? false : !sys;
}
