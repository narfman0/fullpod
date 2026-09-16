import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getCardByName, getDeck, promptReport, useGameSocket } from "./api";
import { HandDock, latestBoard, NO_MARKS, Table, type CardLookups, type CardMarks, type Focus } from "./Board";
import { CardSheet } from "./CardSheet";
import { keywordsIn } from "./keywords";
import { LogText, NamedText, NameLink, type MentionContext } from "./LogText";
import { ManaText } from "./ManaText";
import { StackView } from "./StackView";
import type { BoardCard, Card, DecisionOption, DecisionRequest, GameEvent, StackItem } from "./types";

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

/** A decision button whose card name is a sheet link: tap the name to read the
 *  card, tap the rest of the button to answer. Labels are "name (action · cost)". */
function OptionButton({ o, card, ctx, onAnswer }: { o: DecisionOption; card?: BoardCard; ctx: MentionContext; onAnswer: (id: string) => void }) {
  const name = o.ref?.name;
  const linked = !!name && o.label.startsWith(name);
  return (
    <button title={o.detail} onClick={() => onAnswer(o.id)}>
      {linked ? (
        <>
          <NameLink name={name} card={card} ctx={ctx} />
          <ManaText text={o.label.slice(name.length)} />
        </>
      ) : (
        <ManaText text={o.label} />
      )}
    </button>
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

export function GameView({ gameId, deckId, onExit }: { gameId: string; deckId?: string; onExit: () => void }) {
  const { events, connection, gone, sendDecision, sendStops, sendUndo, mySeat, humanSeats } = useGameSocket(gameId);
  // Until the server names our seat, assume the classic single-human seat.
  const seat = mySeat === undefined ? "You" : mySeat;
  const spectator = seat === null;
  // Stops: smart = Arena-style (mains, blocks, EOT, non-empty stack); full = every window.
  const [fullControl, setFullControl] = useState(false);
  // Card size on the board/hand: 2× on wide screens by default (the phone
  // sizes were tuned for 390px), adjustable with the header slider.
  const [cardScale, setCardScale] = useState<number>(() => {
    try {
      const saved = localStorage.getItem("fullpod.cardScale");
      if (saved) return Math.min(3, Math.max(0.75, Number(saved)));
    } catch {
      /* ignore */
    }
    return window.matchMedia("(min-width: 761px)").matches ? 2 : 1;
  });
  const saveCardScale = (v: number) => {
    setCardScale(v);
    try {
      localStorage.setItem("fullpod.cardScale", String(v));
    } catch {
      /* ignore */
    }
  };
  useEffect(() => {
    if (connection === "open") sendStops(fullControl);
  }, [connection, fullControl, sendStops]);
  const logRef = useRef<HTMLOListElement>(null);
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  // On narrow screens the log is a collapsible drawer under the board.
  const [showLog, setShowLog] = useState(false);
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
    const created = events.find((e) => e.type === "game.created");
    return {
      display: (created?.data.display as Record<string, string> | undefined) ?? {},
      seats: (created?.data.seat_labels as Record<string, string> | undefined) ?? {},
    };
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
  const stackItems = useMemo<StackItem[]>(
    () => (pending?.stack ?? []).map((item) => (typeof item === "string" ? { name: item } : item)),
    [pending],
  );

  // Lazily fetch card data (image + oracle text) for names on the board and stack.
  useEffect(() => {
    if (!board) return;
    const names = new Set<string>();
    for (const p of board) for (const c of [...(p.hand ?? []), ...(p.battlefield ?? [])]) names.add(c.name);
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
  // Board cards by bridge id (attachment names) and by log uid (log mentions).
  const byId = useMemo(() => {
    const m = new Map<string, BoardCard>();
    for (const p of board ?? [])
      for (const c of [...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? [])])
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
      open: (c) => setSheet(c),
      highlight: setMentionUid,
    }),
    [cards, ensureCard, byUid],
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
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.name === name) return setSheet(c);
      setSheet({ name });
    },
    [board],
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
        const kws = keywordsIn(c.rules);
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
  }, [pending, kind, board, refMap]);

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
            const legal = refMap.get(blocker)?.ref?.can_block;
            if (legal && !legal.includes(id)) return; // engine says this pairing is illegal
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
    const actionable = new Set(refMap.keys());
    if (kind === "blockers" && pendingBlocker) {
      // Only the attackers this blocker may legally block light up (when the
      // engine tells us); otherwise every incoming attacker, as before.
      const legal = refMap.get(pendingBlocker)?.ref?.can_block;
      for (const id of incoming) if (!legal || legal.includes(id)) actionable.add(id);
    }
    const attacking = new Set<string>(pending?.already_attacking ?? []);
    if (kind === "blockers") for (const id of incoming) attacking.add(id);
    return {
      actionable,
      selected: kind === "attackers" ? selected : pendingBlocker ? new Set([pendingBlocker]) : new Set(),
      attacking,
      blocks,
      highlight,
    };
  }, [onBoard, kind, refMap, pendingBlocker, incoming, pending, selected, blocks, highlight]);

  const handlers = useMemo(() => ({ onTap, onHold: (c: BoardCard) => setSheet(c) }), [onTap]);

  const ctx = prettyContext(pending?.context, rawBoard?.find((p) => p.is_you)?.name).replace(
    /(\S.*?)'s turn/,
    (m, who) => `${labels.display[who] ?? who}'s turn`,
  );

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
            <span>{refMap.size ? "Tap a glowing card to play it." : "Nothing to play."}</span>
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
      <div className="decision-options">
        {pending.options.map((o) => (
          <OptionButton key={o.id} o={o} card={cardForOption(o)} ctx={mentionCtx} onAnswer={answer} />
        ))}
      </div>
    </div>
  );

  return (
    <div className={`game ${showLog ? "" : "log-hidden"}`} style={{ "--card-scale": cardScale } as React.CSSProperties}>
      <header>
        <h1>Full Pod</h1>
        <button className="link" onClick={onExit}>Leave game</button>
        <button className="link" title="Something wrong? Attach the last events and the pending decision to a note for the host." onClick={() => promptReport(gameId, seat)}>
          Report
        </button>
        <button className="link log-toggle" onClick={() => setShowLog((v) => !v)}>
          {showLog ? "Hide log" : "Show log"}
        </button>
        <button
          className={`link stops ${fullControl ? "on" : ""}`}
          title={fullControl ? "Asking at every priority window" : "Only asking at main phases, blocks, end step, and when the stack is non-empty"}
          onClick={() => setFullControl((v) => !v)}
        >
          {fullControl ? "Full control" : "Smart stops"}
        </button>
        <label className="card-scale" title={`Card size ×${cardScale}`}>
          <span className="muted">🃏</span>
          <input type="range" min={0.75} max={3} step={0.25} value={cardScale} onChange={(e) => saveCardScale(Number(e.target.value))} />
        </label>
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
            {spectator ? "Spectating" : waitingOn.length ? `Waiting for ${waitingOn.map((s) => seatLabel(s)).join(", ")}…` : humanSeats.length > 1 ? "Waiting for the table…" : "Waiting for the opponent…"}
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

      {sheet && <CardSheet card={sheet} info={cards.get(sheet.name)} lookups={lookups} board={board} onClose={() => setSheet(null)} />}
    </div>
  );
}

// Re-export for convenience.
export type { Card };
