import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getBoardAt, getCardByName, getGameEvents, getSharedBoardAt, getSharedGameEvents } from "./api";
import { type CardLookups, faces, type Focus, NO_MARKS, Table } from "./Board";
import { CardPeek, usePeek } from "./CardPeek";
import { CardSheet } from "./CardSheet";
import { LogText, type MentionContext } from "./LogText";
import { matLookup, seatMats } from "./mats";
import { captureRects, lifeChanges, playMoves, type Move, type Rects } from "./motion";
import { roundAt } from "./game/rounds";
import { useMotionEnabled, useSettings } from "./settings";
import { keyboardBusy } from "./shortcuts";
import type { BoardCard, BoardPlayer, Card, DecisionOption, GameEvent } from "./types";

/** Step through a finished game: the board at each snapshot, decisions as
 * they were asked and answered (every seat), the log in sync. Pure client
 * work over the persisted stream — no engine. */
export function Replay({ gameId, at: atSeq, pov: povInit, share, onClose }: { gameId: string; at?: number; pov?: string; share?: boolean; onClose: () => void }) {
  const [events, setEvents] = useState<GameEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0); // index into `stops`
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [focus, setFocus] = useState<Focus>(null);
  const [sheet, setSheet] = useState<BoardCard | null>(null);
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  const logRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    // Without boards: a long game is ~100 KB instead of megabytes; each stop's
    // board is one keyframe, fetched as you scrub (docs/replay-notation.md).
    // `share`: a public game's link, no account (docs/share-replays.md "Share links").
    (share ? getSharedGameEvents : getGameEvents)(gameId, { boards: false }).then(setEvents).catch((e) => setError(String(e)));
  }, [gameId, share]);
  // Keyframes by seq. The current stop's is fetched on demand and the next
  // one prefetched; a stop whose board hasn't arrived keeps showing the last.
  const [keyframes, setKeyframes] = useState<Map<number, BoardPlayer[]>>(new Map());
  const inflight = useRef<Set<number>>(new Set());
  const fetchKeyframe = useCallback(
    (seq: number | undefined) => {
      if (seq === undefined || keyframes.has(seq) || inflight.current.has(seq)) return;
      inflight.current.add(seq);
      (share ? getSharedBoardAt : getBoardAt)(gameId, seq)
        .then((k) => setKeyframes((m) => new Map(m).set(seq, k.board)))
        .catch(() => {})
        .finally(() => inflight.current.delete(seq));
    },
    [gameId, share, keyframes],
  );

  const labels = useMemo(() => {
    const created = events?.find((e) => e.type === "game.created");
    return {
      display: (created?.data.display as Record<string, string> | undefined) ?? {},
      seats: (created?.data.seat_labels as Record<string, string> | undefined) ?? {},
    };
  }, [events]);
  const seatLabel = (seat?: string) => (seat ? labels.seats[seat] ?? seat : "");
  // The mats the table had (docs/board-ui.md "Playmats"), as in a live game.
  const { showMats } = useSettings();
  const matFor = useMemo(() => matLookup(seatMats(events ?? [], labels.seats), showMats), [events, labels, showMats]);
  // Point of view: any human seat that recorded boards (the host "You", or
  // a guest "P2"… at a table). Defaults to the host; switchable.
  const humanSeats = useMemo(() => {
    const created = events?.find((e) => e.type === "game.created");
    const listed = (created?.data.human_seats as string[] | undefined) ?? ["You"];
    const withBoards = new Set(events?.filter((e) => e.type === "board.state").map((e) => e.seat ?? "You"));
    return listed.filter((s) => withBoards.has(s));
  }, [events]);
  const [pov, setPov] = useState<string>(povInit || "You");

  // Stops = every board snapshot from the host's seat ("You"), which is the
  // point of view the replay shows; each stop knows the turn it belongs to.
  const stops = useMemo(() => {
    if (!events) return [] as { index: number; turn: number; seq: number }[];
    const out: { index: number; turn: number; seq: number }[] = [];
    let turn = 0;
    events.forEach((e, i) => {
      if (e.type === "engine.message") {
        const m = String(e.data.text ?? "").match(/^— Turn (\d+)/);
        if (m) turn = Number(m[1]);
      }
      if (e.type === "board.state" && (e.seat ?? "You") === pov) out.push({ index: i, turn, seq: e.seq });
    });
    return out;
  }, [events, pov]);

  const at = stops[Math.min(cursor, Math.max(0, stops.length - 1))];
  const round = useMemo(() => (events && at ? roundAt(events, at.index + 1) : 0), [events, at]);
  // A deep link (`?at=<event seq>`, from a problem report) opens scrubbed to
  // the last stop at or before that event — once, when the stream arrives.
  const jumped = useRef(false);
  useEffect(() => {
    if (jumped.current || atSeq === undefined || !stops.length) return;
    jumped.current = true;
    let idx = 0;
    stops.forEach((s, i) => {
      if (s.seq <= atSeq) idx = i;
    });
    setCursor(idx);
  }, [stops, atSeq]);
  // Motion in the replay: the same setting as the game, and the same event
  // data — stepping forward one stop plays that board's moves; jumps don't.
  const { cardScale, handScale, boardScale, ringScale, tap } = useSettings();
  const motionOn = useMotionEnabled();
  const rootRef = useRef<HTMLDivElement>(null);
  const rectsRef = useRef<Rects>(new Map());
  const prevRef = useRef<{ cursor: number; board: BoardPlayer[] | null }>({ cursor: -1, board: null });
  const [lifeTicks, setLifeTicks] = useState<Map<string, number>>(new Map());
  useEffect(() => {
    fetchKeyframe(at?.seq);
    fetchKeyframe(stops[cursor + 1]?.seq);
  }, [at?.seq, cursor, stops, fetchKeyframe]);
  const lastShown = useRef<BoardPlayer[] | null>(null);
  const rawBoard = useMemo(() => {
    const b = at ? keyframes.get(at.seq) : undefined;
    if (b) lastShown.current = b;
    return b ?? lastShown.current;
  }, [at, keyframes]);
  const board = useMemo<BoardPlayer[] | null>(
    () => rawBoard?.map((p) => ({ ...p, name: labels.display[p.name] ?? p.name })) ?? null,
    [rawBoard, labels],
  );
  useLayoutEffect(() => {
    const before = rectsRef.current;
    const after = captureRects(rootRef.current);
    rectsRef.current = after;
    const prev = prevRef.current;
    prevRef.current = { cursor, board };
    if (!motionOn || !events || !at || prev.cursor < 0 || cursor !== prev.cursor + 1) return;
    const name = (x: string | null | undefined) => (x ? labels.display[x] ?? x : x);
    const moves = ((events[at.index].data.moves as Move[] | undefined) ?? []).map((m) => ({ ...m, from_player: name(m.from_player), to_player: name(m.to_player) }));
    if (moves.length) playMoves(moves, before, after, (n) => cards.get(n)?.image);
    const ticks = lifeChanges(prev.board, board);
    if (ticks.size) {
      setLifeTicks(ticks);
      window.setTimeout(() => setLifeTicks(new Map()), 700);
    }
  });
  // Log lines up to this stop, plus what was asked/answered right after it.
  const window_ = useMemo(() => {
    if (!events || !at) return [] as GameEvent[];
    const next = stops[cursor + 1]?.index ?? events.length;
    return events.slice(Math.max(0, at.index - 40), next);
  }, [events, at, cursor, stops]);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [cursor]);

  // Keyboard: Space play/pause, ←/→ step (docs/board-ui.md "Keyboard").
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (keyboardBusy(e.target) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === " ") setPlaying((p) => !p);
      else if (e.key === "ArrowLeft") setCursor((c) => Math.max(0, c - 1));
      else if (e.key === "ArrowRight") setCursor((c) => Math.min(stops.length - 1, c + 1));
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stops.length]);

  useEffect(() => {
    if (!playing) return;
    if (cursor >= stops.length - 1) {
      setPlaying(false);
      return;
    }
    const t = setTimeout(() => setCursor((c) => Math.min(c + 1, stops.length - 1)), 1600 / speed);
    return () => clearTimeout(t);
  }, [playing, cursor, speed, stops.length]);

  useEffect(() => {
    if (!board) return;
    const names = new Set<string>();
    for (const p of board) for (const c of faces(p)) names.add(c.name);
    const missing = [...names].filter((n) => !cards.has(n));
    if (!missing.length) return;
    let live = true;
    Promise.all(missing.map((n) => getCardByName(n).then((c) => [n, c] as const).catch(() => [n, undefined] as const))).then((pairs) => {
      if (!live) return;
      setCards((prev) => {
        const next = new Map(prev);
        for (const [n, c] of pairs) if (c) next.set(n, c);
        return next;
      });
    });
    return () => {
      live = false;
    };
  }, [board, cards]);

  // Log mentions and legibility badges, same wiring as the live game view.
  const byId = useMemo(() => {
    const m = new Map<string, BoardCard>();
    for (const p of board ?? [])
      for (const c of [...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? [])])
        if (c.id) m.set(c.id, c);
    return m;
  }, [board]);
  const lookups = useMemo<CardLookups>(
    () => ({ oracle: (name) => cards.get(name)?.oracle_text, byId: (id) => byId.get(id) }),
    [cards, byId],
  );
  const byUid = useCallback(
    (uid: string) => {
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.uid === uid) return c;
      return undefined;
    },
    [board],
  );
  const missesRef = useRef(new Set<string>());
  const ensureCard = useCallback(
    async (name: string): Promise<Card | null> => {
      const hit = cards.get(name);
      if (hit) return hit;
      if (missesRef.current.has(name)) return null;
      try {
        const c = await getCardByName(name);
        setCards((prev) => new Map(prev).set(name, c));
        return c;
      } catch {
        missesRef.current.add(name);
        return null;
      }
    },
    [cards],
  );
  const { peek, bind: peekFor, close: closePeek } = usePeek(ensureCard);
  const openSheet = useCallback(
    (c: BoardCard) => {
      closePeek();
      setSheet(c);
    },
    [closePeek],
  );
  const mentionCtx = useMemo<MentionContext>(
    () => ({ card: (name) => cards.get(name), ensure: ensureCard, byUid, open: openSheet, peek: peekFor }),
    [cards, ensureCard, byUid, openSheet, peekFor],
  );

  const optionNames = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const e of events ?? [])
      if (e.type === "decision.requested")
        m.set(
          String(e.data.request_id),
          ((e.data.options as DecisionOption[] | undefined) ?? []).map((o) => o.ref?.name).filter((n): n is string => !!n),
        );
    return m;
  }, [events]);
  const turns = useMemo(() => [...new Set(stops.map((s) => s.turn))], [stops]);
  const jumpToTurn = (t: number) => {
    const i = stops.findIndex((s) => s.turn === t);
    if (i >= 0) setCursor(i);
  };
  const result = events?.find((e) => e.type === "game.finished")?.data.result as string | undefined;

  const closeLabel = share ? "✕ Close" : "← Lobby";
  if (error) return <main className="lobby"><p className="gen-error">{error}</p><button onClick={onClose}>{closeLabel}</button></main>;
  if (!events) return <main className="lobby"><p className="muted">Loading replay…</p></main>;
  if (!stops.length) return <main className="lobby"><p className="muted">This game has no board snapshots to replay.</p><button onClick={onClose}>{closeLabel}</button></main>;

  return (
    <div className="replay game-motion" ref={rootRef} data-motion={motionOn ? "on" : "off"} data-tap={tap} style={{ "--base-scale": cardScale, "--hand-scale": handScale, "--board-scale": boardScale, "--ring-scale": ringScale } as React.CSSProperties}>
      <header className="topbar">
        <span className="brand">Replay</span>
        <button className="link" onClick={onClose}>{closeLabel}</button>
        <span className="muted">{result ?? "unfinished"}</span>
      </header>
      <div className="replay-controls">
        <button onClick={() => setCursor((c) => Math.max(0, c - 1))} disabled={cursor === 0}>‹</button>
        <button className="primary" onClick={() => setPlaying((p) => !p)}>{playing ? "Pause" : "Play"}</button>
        <button onClick={() => setCursor((c) => Math.min(stops.length - 1, c + 1))} disabled={cursor >= stops.length - 1}>›</button>
        <input type="range" min={0} max={stops.length - 1} value={cursor} onChange={(e) => setCursor(Number(e.target.value))} className="scrub" />
        <span className="muted replay-pos" title={`Round ${round} · turn ${at?.turn ?? 0}`}>
          R{round} · T{at?.turn ?? 0} · {cursor + 1}/{stops.length}
        </span>
        {humanSeats.length > 1 && (
          <select value={pov} onChange={(e) => { setPov(e.target.value); setCursor(0); }} title="Whose view">
            {humanSeats.map((s) => (
              <option key={s} value={s}>{seatLabel(s)}'s view</option>
            ))}
          </select>
        )}
        <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))} title="Speed">
          {[0.5, 1, 2, 4].map((s) => (
            <option key={s} value={s}>{s}×</option>
          ))}
        </select>
      </div>
      <div className="replay-turns">
        {turns.map((t) => (
          <button key={t} className={at?.turn === t ? "on" : ""} onClick={() => jumpToTurn(t)}>{t}</button>
        ))}
      </div>
      <section className="board">
        <Table
          board={board}
          // Replays don't resolve token art (`docs/decks.md "Token art"` scoped this
          // to live play); a token still renders its text fallback here.
          images={(card) => cards.get(card.name)?.image}
          marks={NO_MARKS}
          handlers={{ onTap: openSheet, onHold: openSheet, peek: peekFor }}
          lookups={lookups}
          lifeTicks={lifeTicks}
          focus={focus}
          setFocus={setFocus}
          matFor={matFor}
        />
      </section>
      <ol className="log replay-log" ref={logRef}>
        {window_.map((e) => {
          let line: string | null = null;
          // Decision lines carry no engine refs; link the names their options name.
          const names = e.type === "decision.requested" || e.type === "decision.taken" ? optionNames.get(String(e.data.request_id)) ?? [] : [];
          if (e.type === "engine.message") line = String(e.data.text ?? "");
          if (e.type === "decision.requested") line = `${seatLabel(e.seat)} asked: ${String(e.data.message ?? "").replace(/^\[[^\]]*\]\s*/, "").slice(0, 90)}`;
          if (e.type === "decision.taken") line = `${seatLabel(e.seat)} → ${String(e.data.label ?? e.data.choice)}`;
          if (e.type === "game.finished") line = String(e.data.result ?? "Game over");
          return line ? (
            <li key={e.seq} className={`ev ev-${e.type.replace(/\./g, "-")} ${e.seq > (at?.seq ?? 0) ? "ev-after" : ""}`}>
              <LogText text={line} ctx={mentionCtx} names={names} />
            </li>
          ) : null;
        })}
      </ol>
      {peek && !sheet && <CardPeek peek={peek} info={cards.get(peek.card.name)} lookups={lookups} board={board} onGone={closePeek} />}
      {sheet && <CardSheet card={sheet} info={cards.get(sheet.name)} lookups={lookups} board={board} onClose={() => setSheet(null)} />}
    </div>
  );
}
