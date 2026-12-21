import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { setCpuSpeed, setGameVisibility, skipSeat, useGameSocket } from "./api";
import { type Focus, HandDock, ringOrder, Table } from "./Board";
import { continuingFor } from "./game/continuing";
import { CardMenu } from "./game/CardMenu";
import { CardPeek } from "./CardPeek";
import { CardSheet } from "./CardSheet";
import { printedName } from "./faceDown";
import { ChatIcon, ChatPanel } from "./Chat";
import { ActionBar, ButtonPanel, prettyContext } from "./game/DecisionPanel";
import { combatAttacks, withAttacks } from "./game/combat";
import { useBoardMotion } from "./game/useBoardMotion";
import { useCardReader } from "./game/useCardReader";
import { useDecision } from "./game/useDecision";
import { roundAt } from "./game/rounds";
import { CPU_SPEEDS, cpuSpeedHint, cpuSpeedOf, rulesLabel } from "./TableRules";
import { REPEAT_MAX, useGameRecord } from "./game/useGameRecord";
import { GameOverModal } from "./game/GameOver";
import { gameOverFrom, rematchFrom, seatDeckId } from "./game/outcome";
import type { GameSetup } from "./NewGame";
import { ReviewSheet } from "./Review";
import { passUntilTitleFor } from "./game/passUntil";
import { LogText } from "./LogText";
import { matLookup } from "./mats";
import { seatKey } from "./seats";
import { openReport } from "./report";
import { GlyphButton } from "./glyphs";
import { ShareButton, shareLink } from "./share";
import { ShortcutsSheet, useShortcuts, type ShortcutAction, type ShortcutState } from "./shortcuts";
import { RevealTray } from "./RevealTray";
import { StackView } from "./StackView";
import { SettingsSheet } from "./Settings";
import { updateSettings, useMotionEnabled, useSettings } from "./settings";
import type { Card, GameEvent, TableRules } from "./types";

function logLine(e: GameEvent, label: (seat?: string) => string, seat: string | null): string | null {
  switch (e.type) {
    case "seat.joined":
      return `${label(e.seat)}: ${String(e.data.deck ?? "")}`;
    case "engine.message":
      // The loop banner's line is addressed to one seat (server: seat_loop.say_loop):
      // at a table the other people's logs leave it out. So is a `private` line —
      // "You look at: …" names cards in that seat's library (seat_loop.say_looks);
      // the server drops both for everyone else (games.redact), this is the second lock.
      if ((e.data.loop || e.data.private) && e.seat !== seat) return null;
      return String(e.data.text ?? "");
    case "decision.taken": {
      // Another person's pick at the table is `hidden` (games.redact): it
      // may name a card in their library or hand. What they did shows up
      // in the engine's own lines; the pick itself is no log line.
      if (e.data.hidden) return null;
      const why = e.data.rationale ? ` — ${String(e.data.rationale)}` : "";
      return `${label(e.seat)} → ${String(e.data.label ?? e.data.choice)}${why}`;
    }
    case "chat.message":
      return `${String(e.data.name ?? label(e.seat))}: ${String(e.data.text ?? "")}`;
    case "seat.out":
      return `${label(e.seat)} is out of the game`;
    case "undo.requested":
      return `${label(e.seat)} asks the table to undo to ${String(e.data.where ?? "")}…`;
    case "undo.allowed":
      return `The table allows ${label(e.seat)}'s undo`;
    case "undo.denied":
      return `Undo denied by ${(e.data.denied_by as string[] | undefined)?.join(", ") ?? "the table"}`;
    case "game.finished":
      return `Game over: ${String(e.data.result ?? "")}`;
    case "error":
      return `⚠ ${String(e.data.message ?? "")}`;
    default:
      return null;
  }
}

/** The game view: the socket, the settings, and the pieces wired together —
 *  `useGameRecord` (what the stream says), `useCardReader` (reading cards),
 *  `useDecision` (the pending decision as board controls), `useBoardMotion`
 *  (animation), `DecisionPanel` (how a decision is answered). */
export function GameView({
  gameId,
  deckId,
  onExit,
  onPause,
  onConcede,
  onNewGame,
  onReplay,
  canReview = false,
  reviewCostUsd,
  setup,
}: {
  gameId: string;
  deckId?: string;
  onExit: () => void;
  onPause?: () => Promise<void>;
  onConcede?: () => Promise<void>;
  /** Play again: the wizard, prefilled (docs/board-ui.md "Game over"). */
  onNewGame?: (initial: Partial<GameSetup>) => void;
  /** This game's replay from `pov`'s seat, opened at event `at`. */
  onReplay?: (pov?: string, at?: number) => void;
  /** LLM features are on for this account: the paid review is offered. */
  canReview?: boolean;
  reviewCostUsd?: number;
  /** The setup this tab started the game with, when it did. */
  setup?: GameSetup | null;
}) {
  const { events, connection, gone, recovering, sendChat, chatRefused, arrivedSeq, sendDecision, sendError, sendStops, sendUndo, sendPassUntil, sendStopHolding, sendRepeat, sendStopRepeat, sendTakeBack, sendForgetAnswers, mySeat, humanSeats, idleSeatS } = useGameSocket(gameId);
  // Until the server names our seat, assume the classic single-human seat.
  const seat = mySeat === undefined ? "You" : mySeat;
  const spectator = seat === null;
  // Stops: smart = Arena-style (mains, blocks, EOT, non-empty stack); full = every window.
  // Preferences live in the settings store (one sheet for all of them);
  // full control is also sent to the server, which asks at every window.
  const { fullControl, cardScale, handScale, boardScale, ringScale, logOpen, chatOpen, tap, showMats } = useSettings();
  const motionOn = useMotionEnabled();
  const [showSettings, setShowSettings] = useState(false);
  const [showKeys, setShowKeys] = useState(false);
  useEffect(() => {
    if (connection === "open") sendStops(fullControl);
  }, [connection, fullControl, sendStops]);
  const logRef = useRef<HTMLOListElement>(null);
  // Table focus: null = the whole ring; {player} = that board up close (by seat id).
  const [focus, setFocus] = useState<Focus>(null);

  const { rawBoard, labels, ids, seatLabel, mats, board, youName, youSeat, pausable, replaying, pending, holding, holdStopped, askingUndo, loopNotice, repeating, lastBoardEvent, stackItems, revealed, lookedAt, waitingOn, waitingSince, busy, finished, status, logNames } =
    useGameRecord(events, seat, humanSeats);
  // The loop banner, dismissed by its own event seq so the next firing shows again.
  const [loopSeen, setLoopSeen] = useState(-1);
  // How many more times its "Repeat ×N" asks for (the server caps one repeat at REPEAT_MAX).
  const [repeatTimes, setRepeatTimes] = useState(10);
  const matFor = useMemo(() => matLookup(mats, showMats), [mats, showMats]);
  // The deck this seat plays: the one the board was opened with, else the one
  // the record names for the seat the server gave us. Rejoin and Resume from
  // History open the board with only a game id, and without the deck there
  // are no chosen printings, no deck token art and no rest-of-deck list.
  const recordDeckId = useMemo(() => seatDeckId(events, mySeat), [events, mySeat]);
  const seatDeck = deckId ?? recordDeckId;
  const {
    cards,
    deckCards,
    imageFor,
    imageOf,
    byId,
    lookups,
    peek,
    peekFor,
    closePeek,
    sheet,
    setSheet,
    openSheet,
    highlight,
    mentionCtx,
    inspectStack,
    tokenArtFor,
    setTokenArtOverride,
    canSetDeckArt,
  } = useCardReader({
    board,
    stackItems,
    deckId: seatDeck,
  });
  const d = useDecision({ pending, board, seatOfLabel: ids.ofLabel, cards, byId, deckCards, stackItems, highlight, sendDecision, finished, connected: connection === "open" });
  const { kind, onBoard, answer, playerTargets } = d;
  // Every attacker on the table, whoever's, badged with whom it attacks
  // while its combat group is on the board (#89, `game/combat`).
  const attacks = useMemo(() => combatAttacks(lastBoardEvent, seatLabel), [lastBoardEvent, seatLabel]);
  const marks = useMemo(() => withAttacks(d.marks, attacks), [d.marks, attacks]);

  // A clock that ticks only while someone (me included) has been waiting a while.
  // The server says when a seat counts as idle (FULLPOD_IDLE_SEAT_S, five
  // minutes by default); the clock ticks often enough to notice it.
  const idleMs = idleSeatS * 1000;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!pending && waitingSince.size === 0) return;
    const t = window.setInterval(() => setNow(Date.now()), Math.max(500, Math.min(5000, idleMs / 4)));
    return () => window.clearInterval(t);
  }, [pending, waitingSince.size, idleMs]);
  const idleSeats = [...waitingSince].filter(([, t]) => now - t > idleMs).map(([s]) => s);
  // While a CPU thinks, the bar counts the seconds (a clock of its own: the
  // idle clock above ticks only while a person is being waited on).
  const [busyNow, setBusyNow] = useState(() => Date.now());
  useEffect(() => {
    if (!busy || pending) return;
    setBusyNow(Date.now());
    const t = window.setInterval(() => setBusyNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [busy, pending]);
  const busyText = busy
    ? busy.kind === "snapshot"
      ? "Saving the game…"
      : (() => {
          const label = seatLabel(busy.seat ?? undefined);
          const secs = Math.max(0, Math.round((busyNow - busy.since) / 1000));
          const who = !label ? "the CPU" : /\(CPU\)$/.test(label) ? label : `${label} (CPU)`;
          return `Waiting for ${who}… ${secs} s`;
        })()
    : null;
  const amHost = seat === "You";
  // The game's link for someone else: `#share/<id>` opens the live viewer
  // with no account (docs/share-replays.md "Share links"); the address bar
  // (`#game/<id>`) is the same game as a seat holder sees it.
  // Who may watch, read off the stream: game.created says, game.visibility changes it.
  const visibility = useMemo(() => {
    let v: "public" | "private" = "private";
    for (const e of events) {
      if ((e.type === "game.created" || e.type === "game.visibility") && (e.data.visibility === "public" || e.data.visibility === "private")) v = e.data.visibility;
    }
    return v;
  }, [events]);
  // My own decision has sat for a while: nudge the phone and the tab title,
  // before the others see me as idle (three quarters of the way there).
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
    }, idleMs * 0.75);
    return () => window.clearTimeout(t);
  }, [pendingRequestId, idleMs]);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [events]);

  const { onTap, cardOptions, passOption } = d;
  // The tap `useDecision.onTap` turns into a card's menu rather than an answer.
  const opensMenu = useCallback(
    (c: { id?: string }) => (kind === "priority" || kind === "target") && !!c.id && (cardOptions.get(c.id)?.length ?? 0) > 1,
    [kind, cardOptions],
  );
  const handlers = useMemo(() => ({ onTap, onHold: openSheet, peek: peekFor, opensMenu }), [onTap, openSheet, peekFor, opensMenu]);

  // A several-targets prompt asking from one seat's graveyard, exile or hand
  // (Delve: "Select cards from your graveyard (selected 1 of 4)"): the zone
  // sheet answering it stays open across the rounds (docs/board-ui.md
  // "Several targets"); a one-card answer (Regrowth) closes as before.
  const continuing = useMemo(() => continuingFor(pending, board, passOption ? () => answer("no") : undefined), [pending, board, passOption, answer]);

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
  useEffect(() => {
    pendingSince.current = performance.now();
  }, [pendingRequestId]);
  const undoAvailable = !spectator && !finished && pending !== null;
  const { selected, blocks, pendingBlocker, clearSelection, closeCardMenu, manaSelected, payMana } = d;
  const keyState = useCallback(
    (): ShortcutState => ({
      pending,
      kind,
      pendingAge: performance.now() - pendingSince.current,
      selection: [...selected],
      manaSelection: manaSelected,
      blocks: [...blocks],
      blocksHeld: d.shortBlocks.length > 0,
      pendingBlocker,
      // 1-9 answer the button panel, or — while a card's tap-menu is open —
      // the menu, which is the only control on the board just then.
      panelOptions: d.cardMenu ? d.cardMenuOptions : onBoard ? [] : (pending?.options ?? []),
      menuOpen: d.cardMenu !== null,
      undoAvailable,
      ring: ringOrder(board).map(seatKey),
      you: youSeat ?? null,
      focus: focus?.player ?? null,
    }),
    [pending, kind, selected, manaSelected, blocks, d.shortBlocks, pendingBlocker, onBoard, undoAvailable, board, youSeat, focus, d.cardMenu, d.cardMenuOptions],
  );
  const runKey = useCallback(
    (a: ShortcutAction) => {
      switch (a.type) {
        case "answer":
          return answer(a.id);
        case "clear-selection":
          return clearSelection();
        case "close-menu":
          return closeCardMenu();
        case "pay-mana":
          return payMana();
        case "toggle-full-control":
          return updateSettings({ fullControl: !fullControl });
        case "undo":
          return sendUndo(0);
        case "toggle-help":
          return setShowKeys((v) => !v);
        case "focus":
          return setFocus({ player: a.player, peek: a.peek });
        case "unfocus":
          return setFocus(null);
      }
    },
    [answer, clearSelection, closeCardMenu, payMana, fullControl, sendUndo],
  );
  useShortcuts(!status, keyState, runKey);

  const round = useMemo(() => roundAt(events), [events]);
  // The table's rules as recorded on game.created (docs/game-runtime.md "Table rules"); "" for the rulebook.
  const tableRules = useMemo(() => events.find((e) => e.type === "game.created")?.data.rules as Partial<TableRules> | undefined, [events]);
  const rules = useMemo(() => rulesLabel(tableRules), [tableRules]);
  // Player chat (docs/game-runtime.md "Player chat"): on unless the host
  // turned it off — a record from before the setting simply has no chat on
  // its stream. The lines are events, so they are also in the log; the panel
  // is where the conversation is read and written.
  const chatOn = tableRules?.chat !== false;
  // The CPU speed (docs/ai-opponents.md "CPU speed"): the host's control
  // while an XMage-AI seat is at the table — one handed to an LLM pilot at a
  // resume (`game.resumed.cpu_to_llm`) no longer counts.
  const cpuSpeed = useMemo(() => cpuSpeedOf(events), [events]);
  const hasCpu = useMemo(() => {
    const cpus = new Set<string>((events.find((e) => e.type === "game.created")?.data.cpu_seats as string[] | undefined) ?? []);
    for (const e of events) if (e.type === "game.resumed") for (const s of (e.data.cpu_to_llm as string[] | undefined) ?? []) cpus.delete(s);
    return cpus.size > 0;
  }, [events]);
  const [speedBusy, setSpeedBusy] = useState(false);
  const changeCpuSpeed = useCallback(
    (speed: TableRules["cpu_speed"]) => {
      setSpeedBusy(true);
      void setCpuSpeed(gameId, speed)
        .catch(() => {})
        .finally(() => setSpeedBusy(false));
    },
    [gameId],
  );
  const chatMessages = useMemo(() => events.filter((e) => e.type === "chat.message"), [events]);
  const chatShown = chatOn && chatOpen;
  // Unread is what was said while the panel was closed and you were here: the
  // record's head when we connected (`arrivedSeq`) counts as read, so opening
  // a chatty table late — or reloading into one — is not a badge of history.
  const [chatSeen, setChatSeen] = useState(-1);
  const lastChatSeq = chatMessages.length ? chatMessages[chatMessages.length - 1].seq : -1;
  useEffect(() => {
    if (chatShown) setChatSeen(lastChatSeq);
    else if (arrivedSeq !== null) setChatSeen((seen) => Math.max(seen, arrivedSeq));
  }, [chatShown, lastChatSeq, arrivedSeq]);
  const unread = chatShown ? 0 : chatMessages.filter((m) => m.seq > chatSeen).length;
  const ctx = prettyContext(pending?.context, rawBoard?.find((p) => p.is_you)?.name).replace(
    /(\S.*?)'s turn/,
    (m, who) => `${labels.display[who] ?? who}'s turn`,
  );

  const { rootRef, lifeTicks } = useBoardMotion({ lastBoardEvent, board, motionOn, imageFor });
  // Out of the game (dead or conceded) while the table plays on: no more
  // decisions come; the board keeps up and Leave is the way out.
  const out = useMemo(() => events.some((e) => e.type === "seat.out" && e.seat === seat), [events, seat]);
  // Something to forget? Read off the stream, like everything else: an answer
  // logged "(remembered)" with no "Forgot…" after it (docs/board-ui.md
  // "Remembered answers"). The memory itself is the engine's.
  const remembering = useMemo(() => {
    let on = false;
    for (const e of events) {
      if (e.seat !== seat) continue;
      if (e.type === "decision.taken" && String(e.data.label ?? "").includes("(remembered")) on = true;
      else if (e.type === "engine.message" && String(e.data.text ?? "").startsWith("Forgot the remembered")) on = false;
    }
    return on;
  }, [events, seat]);
  // ---- game over (docs/board-ui.md "Game over") ----
  const over = useMemo(() => gameOverFrom(events, { seat, seatLabel, ofLabel: ids.ofLabel, youName }), [events, seat, seatLabel, ids.ofLabel, youName]);
  // Closed once, it stays closed for this game in this tab: the stream says
  // the game ended; the session remembers that you have read it.
  const [overClosed, setOverClosed] = useState(() => gameOverSeen(gameId));
  const [reviewing, setReviewing] = useState(false);
  const closeOver = useCallback(() => {
    setOverClosed(true);
    markGameOverSeen(gameId);
  }, [gameId]);
  const played = round > 0;
  const overActions = {
    onLobby: onExit,
    onReplay: onReplay && played ? () => onReplay(seat ?? undefined) : undefined,
    onPlayAgain: onNewGame && !spectator ? () => onNewGame(rematchFrom(events, { seat, deckId, remembered: setup })) : undefined,
    onViewBoard: over && !over.aborted && !spectator ? closeOver : undefined,
    onReview:
      canReview && over && !over.aborted && !spectator && played
        ? () => {
            closeOver();
            setReviewing(true);
          }
        : undefined,
    reviewCostUsd,
  };

  const concede = useCallback(() => {
    if (!onConcede) return;
    const tail = humanSeats.length > 1 ? "the game goes on without you." : "the game ends now.";
    if (!window.confirm(`Concede? You lose this game and ${tail}`)) return;
    void onConcede().catch(() => {});
  }, [onConcede, humanSeats.length]);

  return (
    <div
      ref={rootRef}
      className={`game ${logOpen ? "" : "log-hidden"}${!logOpen && !chatShown ? " rail-hidden" : ""}`}
      data-motion={motionOn ? "on" : "off"}
      data-tap={tap}
      style={{ "--base-scale": cardScale, "--hand-scale": handScale, "--board-scale": boardScale, "--ring-scale": ringScale } as React.CSSProperties}
    >
      <header>
        <h1>Full Pod</h1>
        {round > 0 && <span className="round" title="Rounds of the table (every player has had a turn)">Round {round}</span>}
        {rules && <span className="round rules" title="This table's rules">{rules}</span>}
        {pausable && onPause && (
          <button className="link" title="Stop for now and pick this game up later from History — it costs nothing while paused" onClick={() => void onPause()}>
            Pause
          </button>
        )}
        <button
          className="link"
          title={
            humanSeats.length > 1
              ? "Back to the lobby; your seat is kept and History offers Rejoin. The table plays on — after a bit your decisions are passed for you until you're back."
              : "Back to the lobby; your seat is kept and History offers Rejoin. The game waits for you."
          }
          onClick={onExit}
        >
          Leave
        </button>
        {onConcede && !spectator && !finished && !out && (
          <button className="link" title="Give up this game: you lose, and the record says so" onClick={concede}>
            Concede
          </button>
        )}
        <GlyphButton glyph="report" label="Report" title="Report: something wrong? Attach where you are, the last events and the pending decision to a note for the host." onClick={report} />
        <ShareButton
          url={shareLink(gameId)}
          title={
            visibility === "private"
              ? "Copy a link to this game. It's private: only the players and the owner can open it — make it Public to let anyone watch."
              : "Copy a link anyone can watch this game with — live, hands hidden, no account needed."
          }
        />
        {amHost && (
          <button
            className="link"
            title={visibility === "private" ? "Private: only the players and the owner can see this game. Click to let anyone signed in watch." : "Public: anyone signed in can watch (hands hidden). Click to make it private."}
            onClick={() => void setGameVisibility(gameId, visibility === "private" ? "public" : "private").catch(() => {})}
          >
            {visibility === "private" ? "Private" : "Public"}
          </button>
        )}
        {amHost && hasCpu && !finished && (
          // How long the XMage-AI seats think, from each one's next think
          // (docs/ai-opponents.md "CPU speed"); the log says when it changed.
          <label className="link cpu-speed" title={`CPU speed: ${cpuSpeedHint(cpuSpeed)}. Changes from each CPU's next think.`}>
            CPUs{" "}
            <select value={cpuSpeed} disabled={speedBusy} onChange={(e) => changeCpuSpeed(e.target.value as TableRules["cpu_speed"])}>
              {CPU_SPEEDS.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label} ({o.secs} s)
                </option>
              ))}
            </select>
          </label>
        )}
        <button
          className={`link stops ${fullControl ? "on" : ""}`}
          title={fullControl ? "Asking at every priority window, including right after your own cast (hold priority)" : "Only asking at main phases, blocks, end step, and when the stack is non-empty; passing after your own cast"}
          onClick={() => updateSettings({ fullControl: !fullControl })}
        >
          {fullControl ? "Full control" : "Smart stops"}
        </button>
        {remembering && !spectator && !finished && !out && (
          // Every "always answer this the same way" this seat gave the engine
          // (docs/board-ui.md "Remembered answers"), dropped in one tap: the
          // questions come back at the next creature. Only here when there is
          // something to forget.
          <button
            className="link"
            title="Ask me again: forget the answers you told this table to always give"
            onClick={sendForgetAnswers}
          >
            Forget answers
          </button>
        )}
        <GlyphButton glyph="settings" label="Settings" title="Settings: motion, card size, log, stops" onClick={() => setShowSettings(true)} />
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
                ? (recovering ?? "Connection dropped (backgrounded phone or flaky wifi) — retrying; the game waits for you")
                : connection === "gone"
                  ? (gone ?? "This game is over")
                  : "Connecting…"
          }
        >
          {connection === "open" ? "● live" : connection === "reconnecting" ? "↻ reconnecting…" : connection === "gone" ? "○ offline" : "connecting…"}
        </span>
        {/* The rail's two icons keep the right end of the header, where a
            phone's scrolling header always shows them. */}
        {(!logOpen || (chatOn && !chatOpen)) && (
          <span className="rail-open">
            {!logOpen && (
              <button className="link log-open" title="Open the game log" aria-label="Open the game log" onClick={() => updateSettings({ logOpen: true })}>
                <LogIcon />
              </button>
            )}
            {chatOn && !chatOpen && (
              <button className="link chat-open" title="Open the table's chat" aria-label="Open the table's chat" onClick={() => updateSettings({ chatOpen: true })}>
                <ChatIcon />
                {unread > 0 && <span className="unread">{unread}</span>}
              </button>
            )}
          </span>
        )}
      </header>

      <section className="table">
        {!status && <StackView items={stackItems} images={imageFor} youName={youName} onInspect={inspectStack} askingId={pending?.source?.id} />}
        {!status && <RevealTray revealed={revealed} lookedAt={lookedAt} images={imageFor} onInspect={openSheet} />}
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
            onTargetPlayer={(seat) => {
              const opt = playerTargets.get(seat);
              if (!opt) return;
              // A pod's attack: the seat tapped is who the selection attacks.
              if (opt.ref?.kind === "defender") d.assignDefender(opt.id);
              else answer(opt.id);
            }}
            focus={focus}
            setFocus={setFocus}
            matFor={matFor}
            seatOfUser={ids.ofUser}
            continuing={continuing}
            requestId={pending?.request_id}
          />
        )}
        {over && (
          // The compact line under the table once the popup is closed.
          <div className="finished">
            <span>{over.headline}.</span>
            <button onClick={onExit}>← Lobby</button>
            {overClosed && (
              <button className="link" onClick={() => setOverClosed(false)}>
                Show result
              </button>
            )}
          </div>
        )}
        {!finished && connection === "gone" && (
          <div className="finished">
            {gone ?? "This game is no longer available."} <button onClick={onExit}>← Lobby</button>
          </div>
        )}
        {/* A promotion parked the game and the board is picking it back up
            (docs/game-runtime.md): say what it is waiting for — the box coming
            back, the engine booting, the record replaying — instead of an
            unexplained "reconnecting…". */}
        {!finished && connection !== "open" && recovering && <div className="picking-up muted">{recovering}</div>}
        {/* The server noticed the same action four times over with nothing
            between (docs/game-runtime.md "Decisions in play"), and — once the
            round has been gone round twice — offers to give its answers again:
            "Repeat ×N" answers the pending question with the repeat marker, so
            it is there only while there is a question to answer. */}
        {loopNotice && loopNotice.seq > loopSeen && (
          <div className="loop-banner">
            <span>
              Looks like you've gone infinite — <LogText text={loopNotice.label} ctx={mentionCtx} names={[loopNotice.label]} />{" "}
              {loopNotice.repeats} times with nothing between.
            </span>
            {loopNotice.steps && !spectator && !finished && !repeating && (
              <form
                className="loop-repeat"
                title={`Give these answers again, until the count or the first question that isn't the loop's: ${loopNotice.steps.join(" → ")}`}
                onSubmit={(e) => {
                  e.preventDefault();
                  sendRepeat(Math.max(1, Math.min(REPEAT_MAX, Math.floor(repeatTimes) || 1)));
                }}
              >
                <button type="submit" disabled={!pending}>
                  Repeat
                </button>
                <label>
                  ×
                  <input
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={REPEAT_MAX}
                    value={repeatTimes}
                    aria-label="How many more times"
                    onChange={(e) => setRepeatTimes(Number(e.target.value))}
                  />
                </label>
              </form>
            )}
            <button className="x" title="Dismiss" aria-label="Dismiss" onClick={() => setLoopSeen(loopNotice.seq)}>
              ×
            </button>
          </div>
        )}
      </section>

      <div className="action-area">
        {pending && onBoard && <ActionBar d={d} pending={pending} ctx={ctx} mentionCtx={mentionCtx} sendError={sendError} stackItems={stackItems} board={board} onPassUntil={sendPassUntil} onStopHolding={sendStopHolding} holdStopped={holdStopped} onTakeBack={sendTakeBack} />}
        {pending && !onBoard && <ButtonPanel d={d} pending={pending} ctx={ctx} mentionCtx={mentionCtx} sendError={sendError} board={board} onStopHolding={sendStopHolding} holdStopped={holdStopped} />}
        {!pending && !status && !finished && (
          <div className="waiting-bar muted" title={!replaying && holding ? passUntilTitleFor(holding) : undefined}>
            {replaying ?? (out ? "You're out of this game — watching it to the end" : spectator ? "Spectating" : askingUndo ? "Asking the table to allow the undo…" : repeating ? `${repeating}…` : holding ? `Passing — ${holding}…` : waitingOn.length ? `Waiting for ${waitingOn.map((s) => seatLabel(s)).join(", ")}…` : busyText ?? (humanSeats.length > 1 ? "Waiting for the table…" : "Waiting for the opponent…"))}
            {!replaying && amHost && busy?.kind === "cpu_think" && cpuSpeed !== "quick" && (
              // A CPU is thinking and the table isn't at the quickest speed:
              // one tap to Quick (docs/ai-opponents.md "CPU speed").
              <button className="link" disabled={speedBusy} title={`Set the CPUs to Quick: ${cpuSpeedHint("quick")}, from each CPU's next think`} onClick={() => changeCpuSpeed("quick")}>
                Faster CPUs
              </button>
            )}
            {!replaying && !spectator && repeating && (
              // The repeat ends itself at the count or the first question the
              // loop has no answer for; this is the person ending it sooner.
              <button className="link" title="Stop repeating: the next question is yours" onClick={sendStopRepeat}>
                Stop
              </button>
            )}
            {!replaying && !spectator && holding && !repeating && (
              // The hold keeps passing through blocks and targets now, so this
              // is the way out of it (docs/board-ui.md "Hold Pass").
              <button className="link" title="Drop the hold and be asked at every stop again" onClick={sendStopHolding}>
                Stop
              </button>
            )}
            {idleSeats.map((s) => (
              <span key={s} className="idle-seat">
                {" "}· {seatLabel(s)} is taking a while
                {amHost && (
                  <button className="link" data-skip-seat={s} title="Answer their decision with the safe default (pass / no blocks) so the table moves on" onClick={() => void skipSeat(gameId, s).catch(() => {})}>
                    Skip
                  </button>
                )}
              </span>
            ))}
          </div>
        )}
      </div>

      {!status && <HandDock you={board?.find((p) => p.is_you) ?? null} images={imageFor} marks={marks} handlers={handlers} lookups={lookups} continuing={continuing} requestId={pending?.request_id} />}

      <aside className="rail">
        <section className="log">
          <h2>
            <span>Game log</span>
            <button className="x log-close" title="Close the log" aria-label="Close the log" onClick={() => updateSettings({ logOpen: false })}>
              ×
            </button>
          </h2>
          <ol ref={logRef}>
            {events.map((e) => {
              const line = logLine(e, seatLabel, seat);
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
        {chatShown && (
          <ChatPanel
            messages={chatMessages}
            seat={seat}
            canSend={!spectator}
            finished={finished}
            refused={chatRefused}
            onSend={sendChat}
            onClose={() => updateSettings({ chatOpen: false })}
            seatLabel={seatLabel}
          />
        )}
      </aside>

      {/* A card that offers several things to do: the menu hangs off it
          (docs/board-ui.md "Several activations on one card"). */}
      {d.cardMenu && !sheet && (
        <CardMenu
          card={d.cardMenu}
          name={byId.get(d.cardMenu)?.name}
          options={d.cardMenuOptions}
          onPick={(id) => {
            d.closeCardMenu();
            d.pick(id);
          }}
          onClose={d.closeCardMenu}
        />
      )}
      {peek && !sheet && (
        <CardPeek peek={peek} info={cards.get(printedName(peek.card))} image={imageOf(peek.card)} lookups={lookups} board={board} tokenArt={peek.card.token ? tokenArtFor(peek.card) : undefined} dimmed={d.whyDimmed(peek.card)} onGone={closePeek} />
      )}
      {sheet && (
        <CardSheet
          card={sheet}
          info={cards.get(printedName(sheet))}
          image={imageOf(sheet)}
          lookups={lookups}
          board={board}
          tokenArt={sheet.token ? tokenArtFor(sheet) : undefined}
          dimmed={d.whyDimmed(sheet)}
          canSetDeckArt={canSetDeckArt}
          onSetTokenArt={setTokenArtOverride}
          onClose={() => setSheet(null)}
        />
      )}
      {showSettings && <SettingsSheet inGame onClose={() => setShowSettings(false)} />}
      {showKeys && <ShortcutsSheet onClose={() => setShowKeys(false)} />}
      {over && !overClosed && <GameOverModal over={over} sub={played ? `${round} round${round === 1 ? "" : "s"}` : undefined} actions={overActions} onClose={closeOver} />}
      {reviewing && seat && (
        <ReviewSheet gameId={gameId} seat={seat} onClose={() => setReviewing(false)} onJump={onReplay ? (seq) => onReplay(seat, seq) : undefined} />
      )}
    </div>
  );
}

// The games whose end this tab has already shown and had closed: the popup
// does not come back for them on its own. Session-only, never the stream.
const SEEN_KEY = "fullpod.gameOverSeen";

function gameOverSeen(gameId: string): boolean {
  try {
    return (JSON.parse(sessionStorage.getItem(SEEN_KEY) ?? "[]") as string[]).includes(gameId);
  } catch {
    return false;
  }
}

function markGameOverSeen(gameId: string): void {
  try {
    const seen = (JSON.parse(sessionStorage.getItem(SEEN_KEY) ?? "[]") as string[]).filter((g) => g !== gameId);
    sessionStorage.setItem(SEEN_KEY, JSON.stringify([...seen.slice(-49), gameId]));
  } catch {
    /* a private window: closed for this mount only */
  }
}

/** A lined page: the log's icon in the header while it is closed. */
function LogIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
      <rect x="3" y="2.5" width="12" height="13" rx="1.5" />
      <path d="M6 6.5h6M6 9.5h6M6 12.5h4" />
    </svg>
  );
}

// Re-export for convenience.
export type { Card };
