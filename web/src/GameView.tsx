import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getCardByName, getDeck, skipSeat, useGameSocket } from "./api";
import { type CardLookups, type CardMarks, commanderCards, faces, type Focus, HandDock, latestBoard, NO_MARKS, Table } from "./Board";
import { CardPeek, usePeek, withPeek } from "./CardPeek";
import { CardSheet } from "./CardSheet";
import { keywordsIn } from "./keywords";
import { LogText, NamedText, NameLink, type MentionContext } from "./LogText";
import { ManaText } from "./ManaText";
import { openReport } from "./report";
import { ShortcutsSheet, useShortcuts, type ShortcutAction, type ShortcutState } from "./shortcuts";
import { StackView } from "./StackView";
import { SettingsSheet } from "./Settings";
import { updateSettings, useMotionEnabled, useSettings } from "./settings";
import { captureRects, lifeChanges, playAttacks, playMoves, type Move, type Rects } from "./motion";
import type { BoardCard, BoardPlayer, Card, DecisionOption, DecisionRequest, GameEvent, StackItem } from "./types";
import { useLongPress } from "./useLongPress";

function logLine(e: GameEvent, label: (seat?: string) => string): string | null {
  switch (e.type) {
    case "seat.joined":
      return `${label(e.seat)}: ${String(e.data.deck ?? "")}`;
    case "engine.message":
      return String(e.data.text ?? "");
    case "decision.taken": {
      const why = e.data.rationale ? ` — ${String(e.data.rationale)}` : "";
      return `${label(e.seat)} → ${String(e.data.label ?? e.data.choice)}${why}`;
    }
    case "game.finished":
      return `Game over: ${String(e.data.result ?? "")}`;
    case "error":
      return `⚠ ${String(e.data.message ?? "")}`;
    default:
      return null;
  }
}

/** A decision button: one control, one action. Press to answer; read the card
 *  behind it the way you read a card on the board — hover (desktop), hold or
 *  right-click — never by a second target inside the button. Keyboard
 *  activation (Enter/Space, `click` with detail 0) answers; pointer clicks are
 *  already handled by the press. Labels are "name (action · cost)". */
function OptionButton({ o, card, ctx, onAnswer }: { o: DecisionOption; card?: BoardCard; ctx: MentionContext; onAnswer: (id: string) => void }) {
  const name = o.ref?.name;
  const target = name ? (card ?? { name }) : undefined;
  const press = useLongPress(
    () => onAnswer(o.id),
    target
      ? () => {
          void ctx.ensure(target.name);
          ctx.open(target);
        }
      : undefined,
  );
  return (
    <button title={o.detail} {...withPeek(press, target && ctx.peek?.(target))} onClick={(e) => e.detail === 0 && onAnswer(o.id)}>
      <ManaText text={o.label} />
    </button>
  );
}

/** Distribute a total across items (Selvala: "Distribute mana among colors"):
 *  one stepper per item within its bounds; Confirm when the total is in range.
 *  Answers `amts:a,b,c`, the same id a quick option uses. */
function MultiAmount({ items, totalMin, totalMax, onAnswer }: { items: { description: string; min: number; max: number; default: number }[]; totalMin: number; totalMax: number; onAnswer: (id: string) => void }) {
  const [vals, setVals] = useState<number[]>(() => items.map((i) => i.default));
  const total = vals.reduce((a, b) => a + b, 0);
  const ok = total >= totalMin && total <= totalMax && vals.every((v, i) => v >= items[i].min && v <= items[i].max);
  const bump = (i: number, d: number) => setVals((v) => v.map((x, j) => (j === i ? Math.max(items[i].min, Math.min(items[i].max, x + d)) : x)));
  return (
    <div className="multi-amount">
      {items.map((it, i) => (
        <div key={i} className="multi-amount-row">
          <ManaText text={it.description} className="multi-amount-name" />
          <button type="button" onClick={() => bump(i, -1)} disabled={vals[i] <= it.min} aria-label={`less ${it.description}`}>−</button>
          <span className="multi-amount-val">{vals[i]}</span>
          <button type="button" onClick={() => bump(i, +1)} disabled={vals[i] >= it.max} aria-label={`more ${it.description}`}>+</button>
        </div>
      ))}
      <div className="multi-amount-foot">
        <span className={`muted ${ok ? "" : "bad"}`}>
          {total} of {totalMin === totalMax ? totalMax : `${totalMin}–${totalMax}`}
        </span>
        <button className="primary" disabled={!ok} onClick={() => onAnswer(`amts:${vals.join(",")}`)}>Confirm</button>
      </div>
    </div>
  );
}

/** Pick a number in [min, max] (Fireball's X, "how many?"): a stepper and the
 *  number typed, answering `amt:N` like the quick buttons beside it. */
function Amount({ min, max, onAnswer }: { min: number; max: number; onAnswer: (id: string) => void }) {
  const [val, setVal] = useState<number>(min);
  const ok = val >= min && val <= max;
  return (
    <div className="multi-amount">
      <div className="multi-amount-row">
        <span className="multi-amount-name muted">{min}–{max}</span>
        <button type="button" onClick={() => setVal((v) => Math.max(min, v - 1))} disabled={val <= min} aria-label="less">−</button>
        <input className="amount-input" type="number" min={min} max={max} value={val} onChange={(e) => setVal(Number(e.target.value))} />
        <button type="button" onClick={() => setVal((v) => Math.min(max, v + 1))} disabled={val >= max} aria-label="more">+</button>
        <button className="primary" disabled={!ok} onClick={() => onAnswer(`amt:${val}`)}>Confirm</button>
      </div>
    </div>
  );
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

/** "T3 PRECOMBAT_MAIN (You-1a2b) YOUR_MAIN" -> "T3 · Precombat main · your turn" */
function prettyContext(ctx: string | undefined, youName: string | undefined): string {
  if (!ctx) return "";
  const m = ctx.match(/^T(\d+)\s*([^(]*)(?:\(([^)]*)\))?/);
  if (!m) return ctx;
  const phase = m[2].split("/")[0].toLowerCase().replace(/_/g, " ").trim();
  const whose = m[3] ? (m[3] === youName ? "your turn" : `${m[3]}'s turn`) : "";
  return [`T${m[1]}`, phase && phase.charAt(0).toUpperCase() + phase.slice(1), whose].filter(Boolean).join(" · ");
}

// Kinds where the board itself is the control; everything else is buttons.
const ON_BOARD = new Set(["priority", "attackers", "blockers", "target", "mana"]);

export function GameView({ gameId, deckId, onExit, onPause }: { gameId: string; deckId?: string; onExit: () => void; onPause?: () => Promise<void> }) {
  const { events, connection, gone, sendDecision, sendError, sendStops, sendUndo, mySeat, humanSeats } = useGameSocket(gameId);
  // Until the server names our seat, assume the classic single-human seat.
  const seat = mySeat === undefined ? "You" : mySeat;
  const spectator = seat === null;
  // Stops: smart = Arena-style (mains, blocks, EOT, non-empty stack); full = every window.
  // Preferences live in the settings store (one sheet for all of them);
  // full control is also sent to the server, which asks at every window.
  const { fullControl, cardScale, showLog } = useSettings();
  const motionOn = useMotionEnabled();
  const [showSettings, setShowSettings] = useState(false);
  const [showKeys, setShowKeys] = useState(false);
  useEffect(() => {
    if (connection === "open") sendStops(fullControl);
  }, [connection, fullControl, sendStops]);
  const logRef = useRef<HTMLOListElement>(null);
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  const [sheet, setSheet] = useState<BoardCard | null>(null);
  // Table focus: null = the whole ring; {player} = that board up close.
  const [focus, setFocus] = useState<Focus>(null);

  // Multi-select state for combat; reset whenever a new decision arrives.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pendingBlocker, setPendingBlocker] = useState<string | null>(null);
  const [blocks, setBlocks] = useState<Map<string, string>>(new Map());

  const rawBoard = useMemo(() => latestBoard(events, seat), [events, seat]);
  // Display labels from game.created: engine usernames -> names, seat ids -> names.
  const labels = useMemo(() => {
    // A resumed game keeps its id and stream but gets new engine usernames:
    // every game.resumed adds to the display map game.created started.
    const display: Record<string, string> = {};
    const seats: Record<string, string> = {};
    for (const e of events) {
      if (e.type !== "game.created" && e.type !== "game.resumed") continue;
      Object.assign(display, (e.data.display as Record<string, string> | undefined) ?? {});
      Object.assign(seats, (e.data.seat_labels as Record<string, string> | undefined) ?? {});
    }
    return { display, seats };
  }, [events]);
  // Pause (park to resume later) is offered only when the record says the
  // game could be resumed: seeded, no XMage-AI seat, never overlapped.
  // Same rule as the server's (history.resume_state), read from the stream.
  const pausable = useMemo(() => {
    const created = events.find((e) => e.type === "game.created")?.data as Record<string, unknown> | undefined;
    if (!created || created.seed === null || created.seed === undefined) return false;
    if (((created.cpu_seats as string[] | undefined) ?? []).length) return false;
    return !events.some((e) => e.type === "game.overlapped" || e.type === "game.resume_failed" || e.type === "game.finished");
  }, [events]);
  // While a resume replays the record, say so where "waiting" would be.
  const replaying = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "board.state" && e.seq > (events.find((r) => r.type === "game.resumed")?.seq ?? Infinity)) return null;
      if (e.type === "engine.message" && /^Replaying decisions…/.test(String(e.data.text ?? ""))) return String(e.data.text);
      if (e.type === "engine.message" && /^Resumed —/.test(String(e.data.text ?? ""))) return null;
    }
    return null;
  }, [events]);
  const seatLabel = useCallback((seat?: string) => (seat ? labels.seats[seat] ?? seat : ""), [labels]);
  const board = useMemo(
    () => rawBoard?.map((p) => ({ ...p, name: labels.display[p.name] ?? p.name })) ?? null,
    [rawBoard, labels],
  );
  const youName = board?.find((p) => p.is_you)?.name;

  const pending = useMemo<DecisionRequest | null>(() => {
    const answered = new Set(events.filter((e) => e.type === "decision.taken").map((e) => String(e.data.request_id)));
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "decision.requested" && e.seat === seat) {
        const req = e.data as unknown as DecisionRequest;
        return answered.has(req.request_id) ? null : req;
      }
    }
    return null;
  }, [events, seat]);
  // The stack, top first (older games recorded bare names — render those name-only).
  // The newest board.state for this seat, with what the engine sent along
  // with it: zone moves since the previous board (motion), the stack and
  // combat (every decision the engine asks carries a board, so these are
  // visible between this seat's own stops).
  const lastBoardEvent = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) if (events[i].type === "board.state" && (events[i].seat ?? seat) === seat) return events[i];
    return null;
  }, [events, seat]);
  const stackItems = useMemo<StackItem[]>(() => {
    const raw = pending?.stack ?? ((lastBoardEvent?.data.stack as StackItem[] | undefined) ?? []);
    return raw.map((item) => (typeof item === "string" ? { name: item } : item));
  }, [pending, lastBoardEvent]);

  // Lazily fetch card data (image + oracle text) for names on the board and stack.
  useEffect(() => {
    if (!board) return;
    const names = new Set<string>();
    for (const p of board) for (const c of faces(p)) names.add(c.name);
    for (const item of stackItems) names.add(item.source_card ?? item.name);
    const missing = [...names].filter((n) => !cards.has(n));
    if (!missing.length) return;
    let live = true;
    Promise.all(missing.map((n) => getCardByName(n).then((c) => [n, c] as const).catch(() => [n, undefined] as const))).then(
      (pairs) => {
        if (!live) return;
        setCards((prev) => {
          const next = new Map(prev);
          for (const [n, c] of pairs) if (c) next.set(n, c);
          return next;
        });
      },
    );
    return () => {
      live = false;
    };
  }, [board, cards]);

  // At a table: who the game is waiting on right now (other humans' unanswered decisions).
  const waitingOn = useMemo(() => {
    if (humanSeats.length < 2) return [] as string[];
    const answered = new Set(events.filter((e) => e.type === "decision.taken").map((e) => String(e.data.request_id)));
    const open = new Map<string, string>();
    for (const e of events) {
      if (e.type === "decision.waiting" && e.data.request_id) open.set(String(e.data.request_id), String(e.data.seat));
    }
    return [...new Set([...open].filter(([rid]) => !answered.has(rid)).map(([, s]) => s))];
  }, [events, humanSeats]);

  // Who is being waited on, and since when (the first unanswered decision.waiting
  // for that seat), so the table can tell "thinking" from "not here".
  const waitingSince = useMemo(() => {
    const answered = new Set(events.filter((e) => e.type === "decision.taken").map((e) => String(e.data.request_id)));
    const since = new Map<string, number>();
    for (const e of events) {
      if (e.type !== "decision.waiting" || !e.data.request_id || answered.has(String(e.data.request_id))) continue;
      const s = String(e.data.seat);
      if (!since.has(s)) since.set(s, e.ts * 1000);
    }
    return since;
  }, [events]);
  // A clock that ticks only while someone (me included) has been waiting a while.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!pending && waitingSince.size === 0) return;
    const t = window.setInterval(() => setNow(Date.now()), 5000);
    return () => window.clearInterval(t);
  }, [pending, waitingSince.size]);
  const IDLE_MS = 60_000;
  const idleSeats = [...waitingSince].filter(([, t]) => now - t > IDLE_MS).map(([s]) => s);
  const amHost = seat === "You";
  // My own decision has sat for a while: nudge the phone and the tab title.
  const pendingRequestId = pending?.request_id;
  useEffect(() => {
    if (!pendingRequestId) {
      document.title = "Full Pod";
      return;
    }
    const t = window.setTimeout(() => {
      document.title = "Your turn — Full Pod";
      try {
        navigator.vibrate?.([120, 60, 120]);
      } catch {
        /* not on this device */
      }
    }, 45_000);
    return () => window.clearTimeout(t);
  }, [pendingRequestId]);

  useEffect(() => {
    setSelected(new Set());
    setPendingBlocker(null);
    setBlocks(new Map());
  }, [pending?.request_id]);

  const finished = events.some((e) => e.type === "game.finished");
  const status = setupStatus(events);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [events]);

  // Your deck's chosen printings (Moxfield-style) win over the default art.
  const [chosenArt, setChosenArt] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    if (!deckId) return;
    getDeck(deckId)
      .then((d) => setChosenArt(new Map(d.mainboard.filter((c) => c.image).map((c) => [c.name, c.image as string]))))
      .catch(() => {});
  }, [deckId]);
  const imageFor = useCallback((name: string) => chosenArt.get(name) ?? cards.get(name)?.image, [cards, chosenArt]);

  // ---- board legibility wiring ----
  // Board cards by engine short id (attachment names) and by log uid (log mentions).
  const byId = useMemo(() => {
    const m = new Map<string, BoardCard>();
    for (const p of board ?? [])
      for (const c of [...commanderCards(p), ...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? [])])
        if (c.id) m.set(c.id, c);
    return m;
  }, [board]);
  const byUid = useCallback(
    (uid: string) => {
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.uid === uid) return c;
      return undefined;
    },
    [board],
  );
  const lookups = useMemo<CardLookups>(
    () => ({ oracle: (name) => cards.get(name)?.oracle_text, byId: (id) => byId.get(id) }),
    [cards, byId],
  );
  // Exact-name fetch for log mentions, remembering misses (candidate spans
  // include non-card words, so 404s are normal and shouldn't repeat).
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
  // Reading a card: hover peeks (desktop), hold / right-click opens the sheet.
  // The sheet replaces any peek, and nothing peeks while a sheet is up (its
  // backdrop takes the pointer).
  const { peek, bind: peekFor, close: closePeek } = usePeek(ensureCard);
  const openSheet = useCallback(
    (c: BoardCard) => {
      closePeek();
      setSheet(c);
    },
    [closePeek],
  );
  // Hovering/holding a log mention glows the matching board permanent.
  const [mentionUid, setMentionUid] = useState<string | null>(null);
  const highlight = useMemo(() => {
    const c = mentionUid ? byUid(mentionUid) : undefined;
    return c?.id ? new Set([c.id]) : new Set<string>();
  }, [mentionUid, byUid]);
  const mentionCtx = useMemo<MentionContext>(
    () => ({
      card: (name) => cards.get(name),
      ensure: ensureCard,
      byUid,
      open: openSheet,
      highlight: setMentionUid,
      peek: peekFor,
    }),
    [cards, ensureCard, byUid, openSheet, peekFor],
  );
  // Names the pending prompt may mention as plain text (option refs, incoming
  // attackers, everything on the board): NamedText links exactly these.
  const knownNames = useMemo(() => {
    const names = new Set<string>();
    for (const o of pending?.options ?? []) if (o.ref?.name) names.add(o.ref.name);
    for (const a of pending?.incoming_attackers ?? []) if (a.name) names.add(a.name);
    for (const c of byId.values()) names.add(c.name);
    return names;
  }, [pending, byId]);
  // Option name → the card to open: the live permanent when the ref is on the
  // board (granted abilities, counters), else the printed card by name.
  const cardForOption = useCallback((o: DecisionOption) => (o.ref?.card ? byId.get(o.ref.card) : undefined), [byId]);
  // Card names named by earlier decisions, so log lines can link them too.
  const optionNamesByRequest = useMemo(() => {
    const m = new Map<string, DecisionOption[]>();
    for (const e of events) if (e.type === "decision.requested") m.set(String(e.data.request_id), (e.data.options as DecisionOption[]) ?? []);
    return m;
  }, [events]);
  const logNames = useCallback(
    (e: GameEvent): string[] => {
      if (e.type !== "decision.taken") return [];
      const opts = optionNamesByRequest.get(String(e.data.request_id)) ?? [];
      const o = opts.find((x) => x.id === e.data.choice);
      return o?.ref?.name ? [o.ref.name] : [];
    },
    [optionNamesByRequest],
  );
  // Inspecting a stack item: prefer the live board card for the source (so
  // granted abilities show); fall back to the printed card by name.
  const inspectStack = useCallback(
    (item: StackItem) => {
      const name = item.source_card ?? item.name;
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.name === name) return openSheet(c);
      openSheet({ name });
    },
    [board, openSheet],
  );

  // ---- decision -> board wiring ----
  const kind = pending?.kind ?? "choice";
  const onBoard = pending !== null && ON_BOARD.has(kind);
  // Only refs that resolve to something visible become on-board controls;
  // anything else is offered as a button so no legal option is ever unreachable.
  const visible = useMemo(() => {
    const ids = new Set<string>();
    const players = new Set<string>();
    for (const p of board ?? []) {
      players.add(p.name);
      for (const c of [...(p.hand ?? []), ...(p.battlefield ?? [])]) if (c.id) ids.add(c.id);
    }
    return { ids, players };
  }, [board]);
  const refMap = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending) for (const o of pending.options) if (o.ref?.card && visible.ids.has(o.ref.card)) m.set(o.ref.card, o);
    return m;
  }, [pending, visible]);
  // Mana sources (ref kind "mana") are offered at every priority window so you
  // can float mana before casting and decide what pays; they are tappable but
  // never lit, and never count as "something to play".
  const manaIds = useMemo(() => new Set([...refMap].filter(([, o]) => o.ref?.kind === "mana").map(([id]) => id)), [refMap]);
  const playable = refMap.size - manaIds.size;
  const playerTargets = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending && kind === "target")
      for (const o of pending.options) {
        const shown = o.ref?.player ? labels.display[o.ref.player] ?? o.ref.player : undefined;
        if (shown && visible.players.has(shown)) m.set(shown, o);
      }
    return m;
  }, [pending, kind, visible, labels]);
  const incoming = useMemo(
    () => new Set((pending?.incoming_attackers ?? []).map((a) => a.id).filter((x): x is string => !!x)),
    [pending],
  );
  const passOption = pending?.options.find((o) => o.id === "no");
  const allOption = pending?.options.find((o) => o.id === "atk:all");
  // Options with no card on the board to tap (players are handled separately).
  const looseOptions = (pending?.options ?? []).filter(
    (o) =>
      o.id !== "no" &&
      o.id !== "atk:all" &&
      !(o.ref?.card && refMap.has(o.ref.card)) &&
      !(o.ref?.player && playerTargets.has(o.ref.player)),
  );

  // "Why can't I target that?" — for creature-target prompts, name the
  // creatures the engine did NOT offer when an obvious keyword explains it.
  // The engine's possibleTargets carries no reasons, so this derives the
  // obvious ones (hexproof/shroud/protection) from current rules text.
  const notTargetable = useMemo(() => {
    if (!pending || kind !== "target" || !board || !/creature/i.test(pending.message)) return [] as { card: BoardCard; reason: string }[];
    const out: { card: BoardCard; reason: string }[] = [];
    for (const p of board)
      for (const c of p.battlefield ?? []) {
        if (!c.id || refMap.has(c.id)) continue;
        if (c.power === undefined && c.toughness === undefined) continue;
        const kws = keywordsIn(c.rules ?? cards.get(c.name)?.oracle_text?.split("\n"));
        const reason = kws.has("shroud")
          ? "shroud"
          : kws.has("hexproof") && !p.is_you
            ? "hexproof"
            : kws.has("protection")
              ? "protection"
              : null;
        if (reason) out.push({ card: c, reason });
      }
    return out.slice(0, 4);
  }, [pending, kind, board, refMap, cards]);

  const answer = useCallback(
    (choice: string) => {
      if (pending) sendDecision(pending.request_id, choice);
    },
    [pending, sendDecision],
  );

  const onTap = useCallback(
    (card: BoardCard) => {
      const id = card.id;
      if (!pending || !id) return;
      switch (kind) {
        case "priority":
        case "target":
        case "mana": {
          const opt = refMap.get(id);
          if (opt) answer(opt.id);
          return;
        }
        case "attackers": {
          if (!refMap.has(id)) return;
          setSelected((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
          });
          return;
        }
        case "blockers": {
          if (refMap.has(id)) {
            // Your creature: pick it (or un-assign it if already blocking).
            if (blocks.has(id)) {
              setBlocks((prev) => {
                const next = new Map(prev);
                next.delete(id);
                return next;
              });
              return;
            }
            setPendingBlocker((cur) => (cur === id ? null : id));
            return;
          }
          if (incoming.has(id) && pendingBlocker) {
            const blocker = pendingBlocker;
            setBlocks((prev) => new Map(prev).set(blocker, id));
            setPendingBlocker(null);
          }
          return;
        }
      }
    },
    [pending, kind, refMap, answer, blocks, incoming, pendingBlocker],
  );

  const marks = useMemo<CardMarks>(() => {
    if (!onBoard) return highlight.size ? { ...NO_MARKS, highlight } : NO_MARKS;
    const actionable = new Set([...refMap.keys()].filter((id) => !manaIds.has(id)));
    if (kind === "blockers" && pendingBlocker) {
      // Every incoming attacker is a candidate; legality is the engine's call
      // (an illegal pair is left unassigned and said so, or becomes the
      // engine's own "select attacker to block" question).
      for (const id of incoming) actionable.add(id);
    }
    const attacking = new Set<string>(pending?.already_attacking ?? []);
    if (kind === "blockers") for (const id of incoming) attacking.add(id);
    return {
      actionable,
      selected: kind === "attackers" ? selected : pendingBlocker ? new Set([pendingBlocker]) : new Set(),
      attacking,
      blocks,
      highlight,
      mana: manaIds,
    };
  }, [onBoard, kind, refMap, manaIds, pendingBlocker, incoming, pending, selected, blocks, highlight]);

  const handlers = useMemo(() => ({ onTap, onHold: openSheet, peek: peekFor }), [onTap, openSheet, peekFor]);

  // Report a problem at exactly this step: the newest event shown, the
  // decision we're on, and the cards it names (then the board) as chips.
  const report = useCallback(() => {
    const names = [...(pending?.options ?? []).map((o) => o.ref?.name).filter((n): n is string => !!n)];
    for (const p of board ?? []) for (const c of [...(p.battlefield ?? []), ...(p.hand ?? [])]) names.push(c.name);
    openReport({
      gameId,
      seat,
      eventSeq: events.length ? events[events.length - 1].seq : undefined,
      requestId: pending?.request_id,
      kind: pending?.kind,
      context: pending?.context,
      suggestedCards: names,
    });
  }, [gameId, seat, events, pending, board]);

  // ---- keyboard (shortcuts.tsx) ----
  // When the pending decision arrived, so Space can ignore one that landed
  // under a held or double-tapped key.
  const pendingSince = useRef(0);
  const pendingId = pending?.request_id;
  useEffect(() => {
    pendingSince.current = performance.now();
  }, [pendingId]);
  const undoAvailable = !spectator && !finished && pending !== null;
  const keyState = useCallback(
    (): ShortcutState => ({
      pending,
      kind,
      pendingAge: performance.now() - pendingSince.current,
      selection: [...selected],
      blocks: [...blocks],
      pendingBlocker,
      panelOptions: onBoard ? [] : (pending?.options ?? []),
      undoAvailable,
    }),
    [pending, kind, selected, blocks, pendingBlocker, onBoard, undoAvailable],
  );
  const runKey = useCallback(
    (a: ShortcutAction) => {
      switch (a.type) {
        case "answer":
          return answer(a.id);
        case "clear-selection":
          setSelected(new Set());
          setBlocks(new Map());
          setPendingBlocker(null);
          return;
        case "toggle-log":
          return updateSettings({ showLog: !showLog });
        case "toggle-full-control":
          return updateSettings({ fullControl: !fullControl });
        case "undo":
          return sendUndo(0);
        case "toggle-help":
          return setShowKeys((v) => !v);
      }
    },
    [answer, showLog, fullControl, sendUndo],
  );
  useShortcuts(!status, keyState, runKey);

  const ctx = prettyContext(pending?.context, rawBoard?.find((p) => p.is_you)?.name).replace(
    /(\S.*?)'s turn/,
    (m, who) => `${labels.display[who] ?? who}'s turn`,
  );

  // ---- motion (docs/board-ui.md "Motion") ----
  // Rects of every anchored element after each render; when a board arrives
  // with moves, the previous render's rects are the "from" and this one's the
  // "to". Read-only on the DOM; never diffs boards.
  const rootRef = useRef<HTMLDivElement>(null);
  const rectsRef = useRef<Rects>(new Map());
  const prevBoardRef = useRef<BoardPlayer[] | null>(null);
  const [lifeTicks, setLifeTicks] = useState<Map<string, number>>(new Map());
  const seenBoardSeq = useRef<number>(-1);
  useLayoutEffect(() => {
    const before = rectsRef.current;
    const after = captureRects(rootRef.current);
    rectsRef.current = after;
    const ev = lastBoardEvent;
    if (!ev || ev.seq === seenBoardSeq.current) return;
    seenBoardSeq.current = ev.seq;
    const prev = prevBoardRef.current;
    prevBoardRef.current = board;
    if (!motionOn || !prev) return;
    const moves = (ev.data.moves as Move[] | undefined) ?? [];
    if (moves.length) playMoves(moves, before, after, imageFor);
    const combat = (ev.data.combat as { attackers?: { id?: string }[]; defending?: string }[] | undefined) ?? [];
    const attackers = combat.flatMap((g) => (g.attackers ?? []).filter((a) => a.id).map((a) => ({ id: a.id as string, defending: g.defending })));
    // Attacks animate once, when they appear (the previous board had none).
    const prevCombat = prevCombatRef.current;
    prevCombatRef.current = attackers.map((a) => a.id).join(",");
    if (attackers.length && !prevCombat) playAttacks(attackers, rootRef.current, after);
    const ticks = lifeChanges(prev, board);
    if (ticks.size) {
      setLifeTicks(ticks);
      window.setTimeout(() => setLifeTicks(new Map()), 700);
    }
  });
  const prevCombatRef = useRef<string>("");

  const actionBar = pending && onBoard && (
    <div className="action-bar">
      <div className="action-text">
        {ctx && <span className="action-ctx">{ctx}</span>}
        {kind === "priority" &&
          (stackItems.length ? (
            <span>
              <strong>{stackItems[0].name}</strong>
              {stackItems[0].owner ? ` (${stackItems[0].owner})` : ""} will resolve — respond or pass.
            </span>
          ) : (
            <span>
              {playable ? "Tap a glowing card to play it." : "Nothing to play."}
              {manaIds.size > 0 && <span className="muted"> Tap a land first to choose what pays.</span>}
            </span>
          ))}
        {kind === "attackers" && <span>Tap creatures to attack{selected.size ? ` · ${selected.size} chosen` : ""}.</span>}
        {kind === "blockers" && (
          <span>
            {pendingBlocker ? "Now tap the attacker it blocks." : "Tap a blocker, then the attacker."}
            {blocks.size ? ` · ${blocks.size} assigned` : ""}
          </span>
        )}
        {kind === "target" && <NamedText text={pending.message.replace(/^\[[^\]]*\]\s*/, "")} names={knownNames} ctx={mentionCtx} />}
        {kind === "target" && notTargetable.length > 0 && (
          <span className="muted">
            {" · Not targetable — "}
            {notTargetable.map((n, i) => (
              <span key={n.card.id ?? i}>
                {i > 0 && ", "}
                <NameLink name={n.card.name} card={n.card} ctx={mentionCtx} />: {n.reason}
              </span>
            ))}
          </span>
        )}
        {kind === "mana" && <span>Tap a mana source.</span>}
        {pending.note && <span className="muted"> {pending.note}</span>}
        {sendError && <span className="decision-error"> {sendError}</span>}
      </div>
      <div className="action-buttons">
        {looseOptions.map((o) => (
          <OptionButton key={o.id} o={o} card={cardForOption(o)} ctx={mentionCtx} onAnswer={answer} />
        ))}
        {kind === "attackers" && (
          <>
            {allOption && <button onClick={() => answer("atk:all")}>Everything</button>}
            <button className="primary" disabled={!selected.size} onClick={() => answer(`atk:${[...selected].join(",")}`)}>
              Attack{selected.size ? ` with ${selected.size}` : ""}
            </button>
          </>
        )}
        {kind === "blockers" && (
          <button
            className="primary"
            disabled={!blocks.size}
            onClick={() => answer(`blk:${[...blocks].map(([b, a]) => `${b}:${a}`).join(",")}`)}
          >
            Declare {blocks.size || ""} block{blocks.size === 1 ? "" : "s"}
          </button>
        )}
        {passOption && (
          <button className={kind === "priority" ? "primary" : ""} onClick={() => answer("no")}>
            {kind === "target" || kind === "mana" ? "Cancel" : passOption.label.replace(" / decline", "")}
          </button>
        )}
      </div>
    </div>
  );

  const buttonPanel = pending && !onBoard && (
    <div className="decision">
      {ctx && <div className="action-ctx">{ctx}</div>}
      <div className="decision-message">
        <NamedText text={pending.message.replace(/^\[[^\]]*\]\s*/, "").replace(/\s*Your hand:.*$/, "")} names={knownNames} ctx={mentionCtx} />
      </div>
      {kind === "multi_amount" && pending.items && <MultiAmount items={pending.items} totalMin={pending.total_min ?? 0} totalMax={pending.total_max ?? 0} onAnswer={answer} />}
      {kind === "amount" && pending.max !== undefined && pending.max - (pending.min ?? 0) > 2 && <Amount min={pending.min ?? 0} max={pending.max} onAnswer={answer} />}
      <div className="decision-options">
        {pending.options.map((o) => (
          <OptionButton key={o.id} o={o} card={cardForOption(o)} ctx={mentionCtx} onAnswer={answer} />
        ))}
      </div>
      {sendError && <div className="decision-error">{sendError}</div>}
    </div>
  );

  return (
    <div ref={rootRef} className={`game ${showLog ? "" : "log-hidden"}`} data-motion={motionOn ? "on" : "off"} style={{ "--card-scale": cardScale } as React.CSSProperties}>
      <header>
        <h1>Full Pod</h1>
        {pausable && onPause && (
          <button className="link" title="Stop for now and pick this game up later from History — it costs nothing while paused" onClick={() => void onPause()}>
            Pause
          </button>
        )}
        <button className="link" title={pausable ? "Leave for good (ends the game)" : undefined} onClick={onExit}>Leave game</button>
        <button className="link" title="Something wrong? Attach where you are, the last events and the pending decision to a note for the host." onClick={report}>
          Report
        </button>
        <button className="link log-toggle" onClick={() => updateSettings({ showLog: !showLog })}>
          {showLog ? "Hide log" : "Show log"}
        </button>
        <button
          className={`link stops ${fullControl ? "on" : ""}`}
          title={fullControl ? "Asking at every priority window" : "Only asking at main phases, blocks, end step, and when the stack is non-empty"}
          onClick={() => updateSettings({ fullControl: !fullControl })}
        >
          {fullControl ? "Full control" : "Smart stops"}
        </button>
        <button className="link" title="Motion, card size, log, stops" onClick={() => setShowSettings(true)}>
          Settings
        </button>
        <button className="link keys-hint" title="Keyboard shortcuts (?)" onClick={() => setShowKeys(true)}>
          Keys
        </button>
        {!spectator && !finished && (
          <button
            className="link undo"
            disabled={!pending}
            title={pending ? "Roll the game back to the start of this turn (long-press: the previous turn)" : "Undo is available while the game waits on you"}
            onClick={() => sendUndo(0)}
            onContextMenu={(e) => {
              e.preventDefault();
              sendUndo(1);
            }}
          >
            ↶ Undo
          </button>
        )}
        <span
          className={`conn conn-${connection}`}
          title={
            connection === "open"
              ? "Connected to the game"
              : connection === "reconnecting"
                ? "Connection dropped (backgrounded phone or flaky wifi) — retrying; the game waits for you"
                : connection === "gone"
                  ? (gone ?? "This game is over")
                  : "Connecting…"
          }
        >
          {connection === "open" ? "● live" : connection === "reconnecting" ? "↻ reconnecting…" : connection === "gone" ? "○ offline" : "connecting…"}
        </span>
      </header>

      <section className="table">
        {!status && <StackView items={stackItems} images={imageFor} youName={youName} onInspect={inspectStack} />}
        {status ? (
          <div className="setup">
            <div className="spinner" />
            <p>{status}</p>
            <p className="muted">Setting up a rules-enforced game — about 20 seconds.</p>
          </div>
        ) : (
          <Table
            lifeTicks={lifeTicks}
            board={board}
            images={imageFor}
            marks={marks}
            handlers={handlers}
            lookups={lookups}
            targetablePlayers={new Set(playerTargets.keys())}
            onTargetPlayer={(name) => {
              const opt = playerTargets.get(name);
              if (opt) answer(opt.id);
            }}
            focus={focus}
            setFocus={setFocus}
          />
        )}
        {finished && (
          <div className="finished">
            {String(events.find((e) => e.type === "game.finished")?.data.result ?? "Game over")}.{" "}
            <button onClick={onExit}>Back to lobby</button>
          </div>
        )}
        {!finished && connection === "gone" && (
          <div className="finished">
            {gone ?? "This game is no longer available."} <button onClick={onExit}>Back to lobby</button>
          </div>
        )}
      </section>

      <div className="action-area">
        {actionBar}
        {buttonPanel}
        {!pending && !status && !finished && (
          <div className="waiting-bar muted">
            {replaying ?? (spectator ? "Spectating" : waitingOn.length ? `Waiting for ${waitingOn.map((s) => seatLabel(s)).join(", ")}…` : humanSeats.length > 1 ? "Waiting for the table…" : "Waiting for the opponent…")}
            {idleSeats.map((s) => (
              <span key={s} className="idle-seat">
                {" "}· {seatLabel(s)} is taking a while
                {amHost && (
                  <button className="link" title="Answer their decision with the safe default (pass / no blocks) so the table moves on" onClick={() => void skipSeat(gameId, s).catch(() => {})}>
                    Skip
                  </button>
                )}
              </span>
            ))}
          </div>
        )}
      </div>

      {!status && <HandDock you={board?.find((p) => p.is_you) ?? null} images={imageFor} marks={marks} handlers={handlers} lookups={lookups} />}

      <section className="log">
        <h2>Game log</h2>
        <ol ref={logRef}>
          {events.map((e) => {
            const line = logLine(e, seatLabel);
            if (!line) return null;
            const control = e.type === "engine.message" && /\bgain(?:s|ed)? control\b/i.test(line);
            return (
              <li key={e.seq} className={`ev ev-${e.type.replace(/\./g, "-")}${control ? " ev-control" : ""}`}>
                <LogText text={line} ctx={mentionCtx} names={logNames(e)} />
              </li>
            );
          })}
        </ol>
      </section>

      {peek && !sheet && <CardPeek peek={peek} info={cards.get(peek.card.name)} lookups={lookups} board={board} onGone={closePeek} />}
      {sheet && <CardSheet card={sheet} info={cards.get(sheet.name)} lookups={lookups} board={board} onClose={() => setSheet(null)} />}
      {showSettings && <SettingsSheet inGame onClose={() => setShowSettings(false)} />}
      {showKeys && <ShortcutsSheet onClose={() => setShowKeys(false)} />}
    </div>
  );
}

// Re-export for convenience.
export type { Card };
