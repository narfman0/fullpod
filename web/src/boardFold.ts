// Boards out of the stream (#76; server: board_delta.py, docs/replay-notation.md
// "Boards are changesets"). A board.state stores `board_delta`, the changes
// from the same seat's previous board; a full `board` (a record from before
// #76, the writer's one-event reset, a socket's board.sync) replaces. Folding
// is pure: unchanged players and cards are shared with the board before.
import type { BoardCard, BoardDelta, BoardPlayer, FieldDelta, GameEvent, ZoneDelta } from "./types";

type Rec = Record<string, unknown>;

/** Whose run of boards an event is in: its seat, the host's for a record older than seats on events. */
export const chainOf = (seat?: string | null): string => seat ?? "You";

export function playerKey(p: BoardPlayer, i: number): string {
  return String(p.seat || p.name || `#${i}`);
}

function keysOf(board: BoardPlayer[]): string[] {
  return board.map(playerKey);
}

function applyFields<T extends object>(obj: T, d: FieldDelta): T {
  const out: Rec = { ...(obj as Rec) };
  for (const k of d.unset ?? []) delete out[k];
  Object.assign(out, d.set ?? {});
  return out as T;
}

function applyZone(cards: unknown, z: ZoneDelta): BoardCard[] {
  const removed = new Set(z.remove ?? []);
  const change = z.change ?? {};
  let out: BoardCard[] = [];
  for (const c of Array.isArray(cards) ? (cards as BoardCard[]) : []) {
    if (c && typeof c === "object" && c.id !== undefined && removed.has(c.id)) continue;
    const ch = c && typeof c === "object" && c.id !== undefined ? change[c.id] : undefined;
    out.push(ch ? applyFields(c, ch) : c);
  }
  const added = z.add ?? [];
  if (Array.isArray(z.at) && z.at.length === added.length) z.at.forEach((n, i) => out.splice(n, 0, added[i]));
  else out.push(...added);
  if (z.order) {
    const byId = new Map(out.map((c) => [c.id, c]));
    out = z.order.flatMap((id) => (byId.has(id) ? [byId.get(id)!] : []));
  }
  return out;
}

/** The board `delta` makes from `prev`. Lenient like the server's: a player or card its base lacks is skipped (the digest says so). */
export function applyDelta(prev: BoardPlayer[], delta: BoardDelta): BoardPlayer[] {
  const keys = keysOf(prev);
  const before = new Map(keys.map((k, i) => [k, prev[i]]));
  const added = delta.add ?? {};
  const changed = delta.players ?? {};
  const out: BoardPlayer[] = [];
  for (const k of delta.seats ?? keys) {
    if (k in added) {
      out.push(added[k]);
      continue;
    }
    let p = before.get(k);
    if (!p) continue;
    const d = changed[k];
    if (d) {
      p = applyFields(p, d);
      for (const [zone, z] of Object.entries(d.zones ?? {})) (p as unknown as Rec)[zone] = applyZone((p as unknown as Rec)[zone], z);
    }
    out.push(p);
  }
  return out;
}

/** The board one board.state makes, given its seat's previous one; null when it carries none. */
export function boardOf(e: GameEvent, prev: BoardPlayer[] | undefined): BoardPlayer[] | null {
  if (e.type !== "board.state") return null;
  if (Array.isArray(e.data.board)) return e.data.board as BoardPlayer[];
  const delta = e.data.board_delta as BoardDelta | undefined;
  if (delta && typeof delta === "object") return applyDelta(prev ?? [], delta);
  return null;
}

export interface Folded {
  /** Every board.state's board, by event seq. */
  bySeq: Map<number, BoardPlayer[]>;
}

type FoldState = { n: number; seen: GameEvent[]; current: Map<string, BoardPlayer[]>; folded: Folded };
// One fold per stream, extended as it grows: a live game appends events
// (a new array, the same event objects), so only the new ones are folded.
const folds = new WeakMap<GameEvent, FoldState>();

/** Every board in `events`, folded once and extended as `events` grows. A
 *  prefix of a stream already folded reads the same fold (its boards are in it). */
export function foldBoards(events: GameEvent[]): Folded {
  if (!events.length) return { bySeq: new Map() };
  let st = folds.get(events[0]);
  if (st && events.length <= st.n && st.seen[events.length - 1] === events[events.length - 1]) return st.folded;
  if (!st || events[st.n - 1] !== st.seen[st.n - 1]) {
    st = { n: 0, seen: events, current: new Map(), folded: { bySeq: new Map() } };
  }
  for (let i = st.n; i < events.length; i++) {
    const e = events[i];
    const chain = chainOf(e.seat);
    const board = boardOf(e, st.current.get(chain));
    if (!board) continue;
    st.current.set(chain, board);
    st.folded.bySeq.set(e.seq, board);
  }
  st.n = events.length;
  st.seen = events;
  folds.set(events[0], st);
  return st.folded;
}

/** JSON with sorted keys and no spaces: what the server's digest is over (`board_delta.canonical`). */
export function canonicalJson(v: unknown): string {
  if (v === null || typeof v !== "object") return JSON.stringify(v) ?? "null";
  if (Array.isArray(v)) return `[${v.map((x) => (x === undefined ? "null" : canonicalJson(x))).join(",")}]`;
  const r = v as Rec;
  const keys = Object.keys(r)
    .filter((k) => r[k] !== undefined)
    .sort();
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(r[k])}`).join(",")}}`;
}

/** The server's digest of a board (sha256 of its canonical JSON, 16 hex); null where the browser has no WebCrypto. */
export async function boardDigest(board: BoardPlayer[]): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  const hash = await subtle.digest("SHA-256", new TextEncoder().encode(canonicalJson(board)));
  return [...new Uint8Array(hash)]
    .slice(0, 8)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

/** Check a folded board against the digest its delta carries, and say so loudly
 *  when it isn't the board the server wrote (a fold bug: every board after it
 *  would be wrong too). Resolves false on a mismatch. */
export async function checkBoard(board: BoardPlayer[] | null, e: GameEvent | null | undefined): Promise<boolean> {
  const want = (e?.data.board_delta as BoardDelta | undefined)?.digest;
  if (!board || !want) return true;
  const got = await boardDigest(board);
  if (got === null || got === want) return true;
  console.error(`[board] the board folded at seq ${e?.seq} is not the one the server wrote (digest ${got}, want ${want})`);
  return false;
}
