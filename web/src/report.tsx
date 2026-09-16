import { useEffect, useState } from "react";
import { reportProblem } from "./api";

/**
 * "Report a problem" (docs/app-health.md): a sheet instead of window.prompt.
 * What happened / what you expected, a category, the cards involved, and —
 * attached without asking — where the reporter was (event seq, pending
 * decision, turn/phase) and the console tail. The server adds the events
 * window, the pending decision and the game's provenance. Opened from the
 * board, a History row, or the lobby (an idea, no game) through
 * `openReport()`, so no screen has to thread the sheet through its props.
 */

export const CATEGORIES: [string, string][] = [
  ["rules", "Rules wrong"],
  ["ui", "Couldn't do it in the UI"],
  ["opponent", "Opponent played badly"],
  ["stuck", "Game stuck / crashed"],
  ["idea", "Idea"],
];

export interface ReportContext {
  gameId?: string;
  seat?: string | null;
  /** The newest event the reporter was looking at (deep link `#replay/<id>?at=<seq>`). */
  eventSeq?: number;
  requestId?: string;
  kind?: string;
  context?: string;
  /** Card names to offer as chips: the pending decision's options first, then the board. */
  suggestedCards?: string[];
}

// ---- console tail: the last few warnings/errors, attached to a report ----
const TAIL_MAX = 30;
const tail: string[] = [];
function push(kind: string, args: unknown[]) {
  const line = `${new Date().toISOString().slice(11, 19)} ${kind}: ${args.map((a) => (a instanceof Error ? a.stack ?? a.message : typeof a === "string" ? a : safeJson(a))).join(" ")}`;
  tail.push(line.slice(0, 500));
  if (tail.length > TAIL_MAX) tail.shift();
}
function safeJson(x: unknown): string {
  try {
    return JSON.stringify(x);
  } catch {
    return String(x);
  }
}
let installed = false;
/** Wrap console.error/warn and window errors once; the originals still run. */
export function installConsoleTail(): void {
  if (installed || typeof window === "undefined") return;
  installed = true;
  for (const kind of ["error", "warn"] as const) {
    const orig = console[kind].bind(console);
    console[kind] = (...args: unknown[]) => {
      push(kind, args);
      orig(...args);
    };
  }
  window.addEventListener("error", (e) => push("uncaught", [e.message, `${e.filename}:${e.lineno}`]));
  window.addEventListener("unhandledrejection", (e) => push("unhandled", [e.reason]));
}
export function consoleTail(): string[] {
  return [...tail];
}

// ---- the sheet ----
type Listener = (ctx: ReportContext | null) => void;
const listeners = new Set<Listener>();
let current: ReportContext | null = null;
export function openReport(ctx: ReportContext): void {
  current = ctx;
  for (const l of listeners) l(ctx);
}
function closeReport(): void {
  current = null;
  for (const l of listeners) l(null);
}

/** Mount once (App): renders the sheet whenever something calls openReport(). */
export function ReportHost() {
  const [ctx, setCtx] = useState<ReportContext | null>(current);
  useEffect(() => {
    listeners.add(setCtx);
    return () => {
      listeners.delete(setCtx);
    };
  }, []);
  if (!ctx) return null;
  return <ReportSheet ctx={ctx} onClose={closeReport} />;
}

function ReportSheet({ ctx, onClose }: { ctx: ReportContext; onClose: () => void }) {
  const [note, setNote] = useState("");
  const [expected, setExpected] = useState("");
  const [category, setCategory] = useState(ctx.gameId ? "" : "idea");
  const [cards, setCards] = useState<Set<string>>(new Set());
  const [extraCard, setExtraCard] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const suggested = [...new Set(ctx.suggestedCards ?? [])].slice(0, 24);
  const toggle = (name: string) =>
    setCards((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  const addExtra = () => {
    const name = extraCard.trim();
    if (!name) return;
    setCards((prev) => new Set(prev).add(name));
    setExtraCard("");
  };
  const submit = async () => {
    if (!note.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const r = await reportProblem({
        game_id: ctx.gameId,
        seat: ctx.seat ?? null,
        note: note.trim(),
        expected: expected.trim(),
        category,
        cards: [...cards],
        event_seq: ctx.eventSeq,
        request_id: ctx.requestId,
        kind: ctx.kind,
        context: ctx.context,
        console: consoleTail(),
      });
      setDone(r.id);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  const where = ctx.context ? prettyWhere(ctx.context) : "";
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet report-sheet" onClick={(e) => e.stopPropagation()}>
        <h3>{ctx.gameId ? "Report a problem" : "Send an idea"}</h3>
        {done ? (
          <>
            <p>Thanks — filed as <code>{done}</code>.{ctx.gameId ? " The host sees it with the game at this exact step." : ""}</p>
            <button className="sheet-close" onClick={onClose}>Close</button>
          </>
        ) : (
          <>
            {ctx.gameId && (
              <p className="muted report-where">
                Attached: this game{where ? ` at ${where}` : ""}{ctx.kind ? ` (${ctx.kind} decision)` : ""}, the recent events, and the console log.
              </p>
            )}
            <div className="chips">
              {CATEGORIES.filter(([k]) => ctx.gameId || k === "idea").map(([k, label]) => (
                <button key={k} type="button" className={`chip ${category === k ? "on" : ""}`} onClick={() => setCategory(category === k ? "" : k)}>
                  {label}
                </button>
              ))}
            </div>
            <label>
              {ctx.gameId ? "What happened?" : "What's the idea?"}
              <textarea autoFocus rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder={ctx.gameId ? "e.g. I wanted to sacrifice Crystal Vein and keep the Forest up" : ""} />
            </label>
            {ctx.gameId && (
              <label>
                What did you expect?
                <textarea rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} />
              </label>
            )}
            {ctx.gameId && (
              <div className="report-cards">
                <span className="muted">Cards involved</span>
                <div className="chips">
                  {suggested.map((name) => (
                    <button key={name} type="button" className={`chip ${cards.has(name) ? "on" : ""}`} onClick={() => toggle(name)}>
                      {name}
                    </button>
                  ))}
                  {[...cards].filter((c) => !suggested.includes(c)).map((name) => (
                    <button key={name} type="button" className="chip on" onClick={() => toggle(name)}>
                      {name}
                    </button>
                  ))}
                </div>
                <input
                  value={extraCard}
                  onChange={(e) => setExtraCard(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), addExtra())}
                  placeholder="Another card name — Enter to add"
                />
              </div>
            )}
            {error && <p className="error">Couldn't send the report: {error}</p>}
            <div className="sheet-actions">
              <button className="primary" disabled={busy || !note.trim()} onClick={() => void submit()}>{busy ? "Sending…" : "Send"}</button>
              <button className="link" onClick={onClose}>Cancel</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** "T3 Precombat Main/Precombat Main (You-1a2b) YOUR_MAIN" → "turn 3, Precombat Main". */
function prettyWhere(ctx: string): string {
  const m = ctx.match(/^T(\d+)\s*([^(/]*)/);
  return m ? `turn ${m[1]}${m[2].trim() ? `, ${m[2].trim().toLowerCase()}` : ""}` : "";
}
