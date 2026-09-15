import { useEffect, useMemo, useRef, useState } from "react";
import { getCardByName, useGameSocket } from "./api";
import { Board } from "./Board";
import type { BoardPlayer, Card, DecisionRequest, GameEvent } from "./types";

function logLine(e: GameEvent): string | null {
  switch (e.type) {
    case "seat.joined":
      return `${e.seat}: ${String(e.data.deck ?? "")}`;
    case "engine.message":
      return String(e.data.text ?? "");
    case "decision.taken": {
      const why = e.data.rationale ? ` — ${String(e.data.rationale)}` : "";
      return `${e.seat} → ${String(e.data.label ?? e.data.choice)}${why}`;
    }
    case "game.finished":
      return `Game over: ${String(e.data.result ?? "")}`;
    case "error":
      return `⚠ ${String(e.data.message ?? "")}`;
    default:
      return null;
  }
}

// Setup progress derived from engine.message before the first board arrives.
function setupStatus(events: GameEvent[]): string {
  let last = "Starting your game…";
  for (const e of events) {
    if (e.type === "engine.message") last = String(e.data.text ?? last);
    if (e.type === "board.state") return "";
  }
  return last;
}

export function GameView({ gameId, onExit }: { gameId: string; onExit: () => void }) {
  const { events, connection, sendDecision } = useGameSocket(gameId);
  const logRef = useRef<HTMLOListElement>(null);
  const [cardImages, setCardImages] = useState<Map<string, string>>(new Map());
  // On narrow screens the log is a collapsible drawer under the board.
  const [showLog, setShowLog] = useState(true);

  // Lazily fetch images for card names that appear on the board.
  useEffect(() => {
    const board = [...events].reverse().find((e) => e.type === "board.state")?.data.board as BoardPlayer[] | undefined;
    if (!board) return;
    const names = new Set<string>();
    for (const p of board) for (const c of [...(p.hand ?? []), ...(p.battlefield ?? [])]) names.add(c.name);
    const missing = [...names].filter((n) => !cardImages.has(n));
    if (!missing.length) return;
    let live = true;
    Promise.all(missing.map((n) => getCardByName(n).then((c) => [n, c.image] as const).catch(() => [n, undefined] as const))).then(
      (pairs) => {
        if (!live) return;
        setCardImages((prev) => {
          const next = new Map(prev);
          for (const [n, img] of pairs) if (img) next.set(n, img);
          return next;
        });
      },
    );
    return () => {
      live = false;
    };
  }, [events, cardImages]);

  const pending = useMemo<DecisionRequest | null>(() => {
    const answered = new Set(events.filter((e) => e.type === "decision.taken").map((e) => String(e.data.request_id)));
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "decision.requested" && e.seat === "You") {
        const req = e.data as unknown as DecisionRequest;
        return answered.has(req.request_id) ? null : req;
      }
    }
    return null;
  }, [events]);

  const finished = events.some((e) => e.type === "game.finished");
  const status = setupStatus(events);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [events]);

  const imageFor = (name: string) => cardImages.get(name);

  return (
    <div className={`game ${showLog ? "" : "log-hidden"}`}>
      <header>
        <h1>Full Pod</h1>
        <button className="link" onClick={onExit}>Leave game</button>
        <button className="link log-toggle" onClick={() => setShowLog((v) => !v)}>
          {showLog ? "Hide log" : "Show log"}
        </button>
        <span className={`conn conn-${connection}`}>{connection}</span>
      </header>

      <section className="table">
        {status ? (
          <div className="setup">
            <div className="spinner" />
            <p>{status}</p>
            <p className="muted">Setting up a rules-enforced game — about 20 seconds.</p>
          </div>
        ) : (
          <Board events={events} images={imageFor} />
        )}

        {pending && (
          <div className="decision">
            <div className="decision-message">{pending.message}</div>
            <div className="decision-options">
              {pending.options.map((o) => (
                <button key={o.id} title={o.detail} onClick={() => sendDecision(pending.request_id, o.id)}>
                  {o.label}
                </button>
              ))}
            </div>
          </div>
        )}
        {finished && <div className="finished">Game over. <button onClick={onExit}>Back to lobby</button></div>}
      </section>

      <section className="log">
        <h2>Game log</h2>
        <ol ref={logRef}>
          {events.map((e) => {
            const line = logLine(e);
            return line ? <li key={e.seq} className={`ev ev-${e.type.replace(/\./g, "-")}`}>{line}</li> : null;
          })}
        </ol>
      </section>
    </div>
  );
}

// Re-export for convenience.
export type { Card };
