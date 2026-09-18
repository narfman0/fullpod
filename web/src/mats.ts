// Playmats (docs/board-ui.md "Playmats"): the styled surface behind a board.
// A mat is a style, not an image — a felt painted from CSS tokens here, with
// nothing bundled — optionally with the player's commander art over it (a
// Scryfall art crop, hotlinked at runtime like every card image). The ids
// match the server's `mats.MATS`; a seat's resolved mat rides on its
// `seat.joined` event, so every viewer and every replay shows the same table.
import type { CSSProperties } from "react";
import type { BoardPlayer, GameEvent, MatChoice } from "./types";

export interface Mat {
  id: string;
  name: string;
  /** What the picker says under the name. */
  hint: string;
  /** The felt: a base tone and the lighter tone the light falls on. */
  base: string;
  light: string;
  /** The border. */
  line: string;
}

/** The felts, in the picker's order: neutrals, then one per colour, gold for
 *  a multicolour deck and steel for a colourless one. Every one is dark
 *  enough for the ink, the accent glow and the pills to read on it. */
export const MATS: Mat[] = [
  { id: "felt", name: "Felt", hint: "the table's own surface", base: "#1c1a17", light: "#232019", line: "#35302a" },
  { id: "slate", name: "Slate", hint: "cool grey", base: "#1b1f24", light: "#262c33", line: "#39414a" },
  { id: "walnut", name: "Walnut", hint: "warm brown", base: "#231810", light: "#33241a", line: "#4a3626" },
  { id: "midnight", name: "Midnight", hint: "deep blue-black", base: "#0f111c", light: "#1a1d2e", line: "#2c3050" },
  { id: "ivory", name: "Ivory", hint: "white's felt", base: "#2a271f", light: "#3a352a", line: "#5a5340" },
  { id: "ocean", name: "Ocean", hint: "blue's felt", base: "#101c2b", light: "#182a40", line: "#274566" },
  { id: "onyx", name: "Onyx", hint: "black's felt", base: "#161118", light: "#231a27", line: "#3d2f44" },
  { id: "ember", name: "Ember", hint: "red's felt", base: "#26120f", light: "#3a1c17", line: "#5c2f28" },
  { id: "forest", name: "Forest", hint: "green's felt", base: "#0f1f16", light: "#183024", line: "#2a4d3a" },
  { id: "gold", name: "Gold", hint: "a multicolour felt", base: "#26200f", light: "#3a3018", line: "#5c4d2a" },
  { id: "steel", name: "Steel", hint: "a colourless felt", base: "#1c1e21", light: "#292c31", line: "#41464e" },
];

export const AUTO = "auto";
const BY_ID = new Map(MATS.map((m) => [m.id, m]));

/** A faint grain over every felt, drawn here (an SVG noise tile) so no
 *  texture is bundled. */
const GRAIN =
  "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/><feColorMatrix values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0.06 0'/></filter><rect width='100%' height='100%' filter='url(%23n)'/></svg>\")";

/** The CSS tokens a board element gets for its mat (`board.css` reads
 *  `--mat-bg`, `--mat-line`, `--mat-art`). The plain felt sets none, so the
 *  element keeps the surface it always had. */
export function matVars(mat: MatChoice | undefined, art?: string): CSSProperties | undefined {
  const m = mat && BY_ID.get(mat.style);
  if (!m) return undefined;
  const vars: Record<string, string> = {};
  if (m.id !== "felt") {
    vars["--mat-bg"] = `${GRAIN}, radial-gradient(ellipse 120% 80% at 50% 0%, ${m.light}, ${m.base} 70%)`;
    vars["--mat-line"] = m.line;
  }
  if (mat.art && art) vars["--mat-art"] = `url("${art}")`;
  return vars as CSSProperties;
}

/** A swatch's look in the picker: the felt alone. */
export function swatchStyle(id: string): CSSProperties {
  const m = BY_ID.get(id) ?? MATS[0];
  return { background: `radial-gradient(ellipse at 50% 0%, ${m.light}, ${m.base} 70%)`, borderColor: m.line };
}

/** The art crop of a Scryfall card image: the same file under `art_crop`
 *  instead of `normal`/`large`/`small` (one CDN path per print). Undefined
 *  for anything that isn't one — then the felt shows alone. */
export function artCrop(image: string | undefined): string | undefined {
  if (!image) return undefined;
  const m = /^(https:\/\/cards\.scryfall\.io\/)(small|normal|large|border_crop)(\/.+)$/.exec(image);
  return m ? `${m[1]}art_crop${m[3]}` : undefined;
}

/** Each seat's mat as the record has it, by the player's display name (the
 *  board names players by label): `seat.joined` carries the mat the driver
 *  resolved; a seat without one keeps its mat to itself. */
export function seatMats(events: GameEvent[], seatLabels: Record<string, string>): Map<string, MatChoice> {
  const mats = new Map<string, MatChoice>();
  for (const e of events) {
    if (e.type !== "seat.joined" || !e.seat) continue;
    const mat = e.data.mat as MatChoice | undefined;
    if (mat && typeof mat.style === "string") mats.set(seatLabels[e.seat] ?? e.seat, mat);
  }
  return mats;
}

/** The mat a board shows: yours always, an opponent's unless "Show
 *  opponents' mats" is off in Settings (then their plain felt). */
export function matLookup(mats: Map<string, MatChoice>, showOpponents: boolean): (p: BoardPlayer) => MatChoice | undefined {
  return (p) => (p.is_you || showOpponents ? mats.get(p.name) : undefined);
}

/** The `by_commander` key: the commander's name; partners by both, sorted. */
export function commanderKey(commanders: string[]): string {
  return [...commanders].sort().join(" / ");
}
