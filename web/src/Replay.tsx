import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getBoardAt, getCardByName, getGameEvents, getGameInfo, getSharedBoardAt, getSharedGameEvents } from "./api";
import { type CardLookups, faces, type Focus, NO_MARKS, Table } from "./Board";
import { CardPeek, usePeek } from "./CardPeek";
import { CardSheet } from "./CardSheet";
import { ReviewSheet } from "./Review";
import { ShareButton, shareLink } from "./share";
import { LogText, type MentionContext } from "./LogText";
import { matLookup, seatMats } from "./mats";
import { seatedBoard, seatIds } from "./seats";
import { captureRects, lifeChanges, playMoves, type Move, type Rects } from "./motion";
import { roundAt } from "./game/rounds";
import { useMotionEnabled, useSettings } from "./settings";
import { keyboardBusy } from "./shortcuts";
import type { BoardCard, BoardPlayer, Card, DecisionOption, GameEvent } from "./types";

/** Step through a game: the board at each snapshot, decisions as they were
 * asked and answered (every seat), the log in sync. Pure client work over
 * the stream — no engine. A running game is the same viewer with a tail
 * that grows (docs/spectate.md): it opens at the live edge and follows it;
 * scrub back and the timeline is the replay's over what has happened so
 * far; reach the end again and it is live. */
export function Replay({ gameId, at: atSeq, pov: povInit, share, onClose, closeLabel: closeLabelProp }: { gameId: string; at?: number; pov?: string; share?: boolean; onClose: () => void; closeLabel?: string }) {
  const [events, setEvents] = useState<GameEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0); // index into `stops`
  // Live = the server still runs this game; the tail is polled while it does.
  const [live, setLive] = useState(false);
  const lastSeq = useRef(-1);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [focus, setFocus] = useState<Focus>(null);
  const [sheet, setSheet] = useState<BoardCard | null>(null);
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  // The after-action report (docs/game-review.md): a sheet over the replay,
  // whose "Show me" scrubs to the stop at or before the cited event.
  const [reviewOpen, setReviewOpen] = useState(false);
  const logRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    // Without boards: a long game is ~100 KB instead of megabytes; each stop's
    // board is one keyframe, fetched as you scrub (docs/replay-notation.md).
    // `share`: a public game's link, no account (docs/share-replays.md "Share links").
    // The info read says whether the game is still running: the events alone
    // can't (an interrupted game has no game.finished either).
    Promise.all([
      (share ? getSharedGameEvents : getGameEvents)(gameId, { boards: false }),
      getGameInfo(gameId, share).catch(() => null),
    ])
      .then(([evs, info]) => {
        lastSeq.current = evs.length ? evs[evs.length - 1].seq : -1;
        setLive(!!info?.live && !evs.some((e) => e.type === "game.finished"));
        setEvents(evs);
      })
      .catch((e) => setError(String(e)));
  }, [gameId, share]);
  // Keyframes by seq. The current stop's is fetched on demand and the next
  // one prefetched; a stop whose board hasn't arrived keeps showing the last.
  const [keyframes, setKeyframes] = useState<Map<number, BoardPlayer[]>>(new Map());
  // The live tail: poll `?since=` (with boards — a poll is a handful of events,
  // and their boards become keyframes directly) every 2 s while the tab is
  // visible; every fifth poll re-asks the info read whether the game still
  // runs. Polling rather than the game socket so a share link (no account,
  // no socket) plays live the same way; a socket is a later refinement.
  useEffect(() => {
    if (!live || !events) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let polls = 0;
    const tick = async () => {
      if (stopped) return;
      if (document.visibilityState === "visible") {
        try {
          const fresh = await (share ? getSharedGameEvents : getGameEvents)(gameId, { since: lastSeq.current + 1 });
          if (stopped) return;
          if (fresh.length) {
            lastSeq.current = fresh[fresh.length - 1].seq;
            setKeyframes((m) => {
              const next = new Map(m);
              for (const e of fresh) if (e.type === "board.state" && e.data.board) next.set(e.seq, e.data.board as BoardPlayer[]);
              return next;
            });
            setEvents((prev) => [
              ...(prev ?? []),
              ...fresh.map((e) => (e.type === "board.state" && e.data.board ? { ...e, data: { ...e.data, board: undefined, board_ref: e.seq } } : e)),
            ]);
            if (fresh.some((e) => e.type === "game.finished")) {
              setLive(false);
              return;
            }
          }
          if (++polls % 5 === 0 && !(await getGameInfo(gameId, share)).live) {
            setLive(false);
            return;
          }
        } catch {
          // A 404 means the game is gone from the server (a restart); anything
          // else is a blip. Either way the fifth failed tick calls it over.
          if (++polls % 5 === 0) {
            setLive(false);
            return;
          }
        }
      }
      timer = setTimeout(tick, 2000);
    };
    timer = setTimeout(tick, 2000);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, events !== null, gameId, share]);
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
  const matFor = useMemo(() => matLookup(seatMats(events ?? []), showMats), [events, showMats]);
  // The joins to a seat id (`seats.ts`): an older record's board has only labels.
  const ids = useMemo(() => seatIds(events ?? []), [events]);
  // Point of view: any human seat that recorded boards (the host "You", or
  // a guest "P2"… at a table). Defaults to the host; switchable.
  const humanSeats = useMemo(() => {
    const created = events?.find((e) => e.type === "game.created");
    const listed = (created?.data.human_seats as string[] | undefined) ?? ["You"];
    const withBoards = new Set(events?.filter((e) => e.type === "board.state").map((e) => e.seat ?? "You"));
    return listed.filter((s) => withBoards.has(s));
  }, [events]);
  const [pov, setPov] = useState<string>(povInit || "You");
  // A spectator has no claim to "You": watch from the first seat that
  // recorded boards (the host's, labelled by their name) unless a link said.
  useEffect(() => {
    if (humanSeats.length && !humanSeats.includes(pov)) setPov(humanSeats[0]);
  }, [humanSeats, pov]);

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

  const last = Math.max(0, stops.length - 1);
  const at = stops[Math.min(cursor, last)];
  const jumpToSeq = useCallback(
    (seq: number) => {
      let idx = 0;
      stops.forEach((s, i) => {
        if (s.seq <= seq) idx = i;
      });
      setPlaying(false);
      setCursor(idx);
      setReviewOpen(false);
    },
    [stops],
  );
  const round = useMemo(() => (events && at ? roundAt(events, at.index + 1) : 0), [events, at]);
  // The live edge: the cursor on the last stop of a running game. Opening a
  // live game lands there and new stops carry the cursor along; scrubbing
  // back leaves it (the tail keeps growing without moving the cursor);
  // reaching the end again — by ›, the scrubber, play, or Live — is live.
  const atEdge = live && cursor >= last;
  const seen = useRef(0);
  useEffect(() => {
    const was = seen.current;
    seen.current = stops.length;
    if (stops.length < was + 1) return;
    if (live && cursor >= was - 1) setCursor(last);
    else if (cursor > last) setCursor(last);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stops.length, live]);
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
  // Its names are labels already (the stream's rewrite); every player gets a seat id.
  const board = useMemo<BoardPlayer[] | null>(() => seatedBoard(rawBoard, ids), [rawBoard, ids]);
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
      setPlaying(false); // at the end; on a running game that is live, and stays there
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
  // The sheet reads the card index for any card the board sends without
  // `rules` (#78: printed text stays out of the stream), so opening it
  // fetches a name nothing prefetched — a graveyard card under the top one,
  // a revealed or looked-at card.
  const openSheet = useCallback(
    (c: BoardCard) => {
      closePeek();
      setSheet(c);
      void ensureCard(c.name);
    },
    [closePeek, ensureCard],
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
  // Who may open a link to this game: public, off the stream (game.created
  // says, game.visibility changes it) — the same gate as the History row's
  // share button (docs/share-replays.md "Share links").
  const isPublic = useMemo(() => {
    let v = false;
    for (const e of events ?? []) {
      if (e.type === "game.created" && e.data.visibility) v = e.data.visibility === "public";
      else if (e.type === "game.visibility") v = e.data.visibility === "public";
    }
    return v;
  }, [events]);

  const closeLabel = closeLabelProp ?? (share ? "✕ Close" : "← Lobby");
  if (error) return <main className="lobby"><p className="gen-error">{error}</p><button onClick={onClose}>{closeLabel}</button></main>;
  if (!events) return <main className="lobby"><p className="muted">Loading…</p></main>;
  if (!stops.length && !live) return <main className="lobby"><p className="muted">This game has no board snapshots to replay.</p><button onClick={onClose}>{closeLabel}</button></main>;
  if (!stops.length) return <main className="lobby"><p className="muted">Waiting for the first board — the game is just starting.</p><button onClick={onClose}>{closeLabel}</button></main>;

  return (
    <div className="replay game-motion" ref={rootRef} data-motion={motionOn ? "on" : "off"} data-tap={tap} data-live={live ? (atEdge ? "edge" : "behind") : undefined} style={{ "--base-scale": cardScale, "--hand-scale": handScale, "--board-scale": boardScale, "--ring-scale": ringScale } as React.CSSProperties}>
      <header className="topbar">
        <span className="brand">{live ? "Live" : "Replay"}</span>
        <button className="link" onClick={onClose}>{closeLabel}</button>
        {live ? (
          atEdge ? (
            <span className="live-pill live-edge" title="Showing the latest board; new turns arrive as they happen">● live</span>
          ) : (
            <button className="live-pill live-behind" title="Jump to the latest board and follow the game" onClick={() => { setPlaying(false); setCursor(last); }}>▶ Live</button>
          )
        ) : (
          <span className="muted">{result ?? "unfinished"}</span>
        )}
        {!live && !share && result && <button className="link" title="What could you have done better? An AI coach reads the game and says (a few cents)" onClick={() => setReviewOpen(true)}>Review</button>}
        {isPublic && turns.length > 0 && <ShareButton url={shareLink(gameId)} title={live ? "Copy a link anyone can watch this game with — live, hands hidden, no account needed" : "Copy a link that opens this replay for anyone, no account needed"} />}
      </header>
      <div className="replay-controls">
        <button onClick={() => setCursor((c) => Math.max(0, c - 1))} disabled={cursor === 0}>‹</button>
        <button className="primary" onClick={() => setPlaying((p) => !p)} disabled={atEdge && !playing} title={atEdge ? "Caught up — the game plays as it happens" : undefined}>{playing ? "Pause" : "Play"}</button>
        <button onClick={() => setCursor((c) => Math.min(last, c + 1))} disabled={cursor >= last}>›</button>
        <input type="range" min={0} max={last} value={Math.min(cursor, last)} onChange={(e) => setCursor(Number(e.target.value))} className="scrub" />
        <span className="muted replay-pos" title={`Round ${round} · turn ${at?.turn ?? 0}`}>
          R{round} · T{at?.turn ?? 0} · {Math.min(cursor, last) + 1}/{stops.length}
        </span>
        {humanSeats.length > 1 && (
          <select value={pov} onChange={(e) => { setPov(e.target.value); if (!atEdge) setCursor(0); }} title="Whose view">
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
          seatOfUser={ids.ofUser}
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
          // What the table said, where it was said (docs/game-runtime.md
          // "Player chat"): a replay is a record, and the chat is part of it.
          if (e.type === "chat.message") line = `${String(e.data.name ?? seatLabel(e.seat))}: ${String(e.data.text ?? "")}`;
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
      {reviewOpen && <ReviewSheet gameId={gameId} seat={pov} onClose={() => setReviewOpen(false)} onJump={jumpToSeq} />}
    </div>
  );
}
