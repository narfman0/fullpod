// Everything the game view derives from the event stream alone: the board,
// display labels, the pending decision, the stack, who the table waits on.
// Pure reads of `events` — no state of its own (docs/board-ui.md: the client
// never holds mutable board state).
import { useCallback, useEffect, useMemo } from "react";
import { latestBoard } from "../Board";
import { checkBoard, foldBoards } from "../boardFold";
import { seatMats } from "../mats";
import { seatedBoard, seatIds, seatKey } from "../seats";
import { TURN_LINE } from "./rounds";
import type { DecisionOption, DecisionRequest, GameEvent, RevealedPile, StackItem } from "../types";

/** The most rounds one "Repeat ×N" may ask for: the driver's
 *  `bridge_protocol.REPEAT_MAX`, which clamps whatever is sent. Not on the
 *  API surface, so it is mirrored here; change both together. */
export const REPEAT_MAX = 100;

// Setup progress derived from engine.message before the first board arrives.
export function setupStatus(events: GameEvent[]): string {
  let last = "Starting your game…";
  for (const e of events) {
    if (e.type === "engine.message") last = String(e.data.text ?? last);
    if (e.type === "board.state") return "";
  }
  return last;
}

export function useGameRecord(events: GameEvent[], seat: string | null, humanSeats: string[]) {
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
  // game could be resumed: seeded, no XMage-AI seat unless the engine keeps a
  // saved board for the game (docs/save-resume.md "Snapshots"), never
  // overlapped. Same rule as the server's (history.resume_state), read from
  // the stream.
  const pausable = useMemo(() => {
    const created = events.find((e) => e.type === "game.created")?.data as Record<string, unknown> | undefined;
    // The server says `seeded`, never the seed itself (games.redact); a record
    // read whole (a finished game, the owner) still carries `seed`.
    const seeded = created?.seeded ?? (created?.seed !== null && created?.seed !== undefined);
    if (!created || !seeded) return false;
    if (((created.cpu_seats as string[] | undefined) ?? []).length && !created.snapshot) return false;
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
  // Each seat's playmat, by seat id (docs/board-ui.md "Playmats").
  const mats = useMemo(() => seatMats(events), [events]);
  // The board as the server sent it — its names are labels already (the
  // stream's rewrite, `make_prettifier`) — with a seat id on every player
  // (`seats.ts`; an older record's board gets one here).
  const ids = useMemo(() => seatIds(events), [events]);
  const board = useMemo(() => seatedBoard(rawBoard, ids), [rawBoard, ids]);
  const you = board?.find((p) => p.is_you);
  const youName = you?.name;
  const youSeat = you ? seatKey(you) : undefined;

  // The newest unanswered request for this seat. Two can be open at once —
  // the engine's question and a table question laid over it (another
  // seat's undo asking for consent, docs/game-runtime.md "Undo") — so an
  // answered newer one hands the older back rather than hiding it. A
  // request from before a park died with the engine that asked it (the
  // resume asks again under a new id), so the scan stops there: before it
  // did, the park's last question came back as pending between every
  // answer and the next prompt, and a priority one ended a several-source
  // payment after its first source (#51).
  const pending = useMemo<DecisionRequest | null>(() => {
    const answered = new Set(events.filter((e) => e.type === "decision.taken").map((e) => String(e.data.request_id)));
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "game.finished" || e.type === "game.parked" || e.type === "game.resumed") return null;
      if (e.type === "decision.requested" && e.seat === seat) {
        const req = e.data as unknown as DecisionRequest;
        if (!answered.has(req.request_id)) return req;
      }
    }
    return null;
  }, [events, seat]);
  // A "Pass until…" hold passing right now (docs/board-ui.md "Hold Pass"): the
  // driver passes for this seat and logs each pass as "Pass — holding for …".
  // What to say instead of "waiting", so the run of passes doesn't read as a
  // frozen game. A hold that survives a question keeps going behind it — that
  // is the request's own `holding`, shown by the panel, not this.
  // Our undo request is out to the table (docs/game-runtime.md "Undo"): from
  // the undo.requested until the table's answer or our next question.
  const askingUndo = useMemo<boolean>(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.seat !== seat) continue;
      if (e.type === "undo.requested") return true;
      if (e.type === "undo.allowed" || e.type === "undo.denied" || e.type === "decision.requested") return false;
    }
    return false;
  }, [events, seat]);
  const holding = useMemo<string | null>(() => {
    if (pending) return null;
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.seat !== seat) continue;
      // The player's own "Stop holding" (server: Game.stop_pass_until): the
      // last decision event is still a held pass, so the run ends on this.
      if (e.type === "engine.message" && e.data.hold_ended) return null;
      // A question asked with the hold armed carries its label (`decision_meta`):
      // answering blocks doesn't drop the hold, so the bar keeps saying so —
      // and keeps offering Stop — in the gap before the next held pass.
      if (e.type === "decision.requested") return (e.data.holding as string | undefined) ?? null;
      if (e.type === "decision.taken") {
        const m = /^Pass — (holding for .*)$/.exec(String(e.data.label ?? ""));
        if (m) return m[1];
      }
    }
    return null;
  }, [events, seat, pending]);
  // Stopped while this very question was on screen: `stop_pass_until` answers
  // nothing, so the request keeps the `holding` it was asked with and only the
  // `hold_ended` message after it says the hold is gone. Without this the panel
  // would go on offering Stop to a hold that is already stopped.
  const holdStopped = useMemo<boolean>(() => {
    if (!pending?.holding) return false;
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.seat !== seat) continue;
      if (e.type === "engine.message" && e.data.hold_ended) return true;
      if (e.type === "decision.requested" && String(e.data.request_id) === pending.request_id) return false;
    }
    return false;
  }, [events, seat, pending]);
  // The loop detector's banner (docs/game-runtime.md "Decisions in play"):
  // the newest `loop.detected` for this seat, for the rest of the turn it
  // fired in — the server posts one a loop (the first action taken four
  // times, or a round it offers that the banner does not name yet), and a
  // turn line is the end of the premise. `steps` is the round a "Repeat ×N"
  // would give again, from the newest `loop.repeatable` of the same turn: the
  // server reads the round off the answers and offers it once it has gone
  // round twice, with the banner or an answer or two after it. A round
  // offered before a park is gone (the resumed game's watch starts afresh).
  const loopNotice = useMemo<{ seq: number; label: string; repeats: number; steps: string[] | null } | null>(() => {
    let detected: GameEvent | null = null;
    let repeatable: GameEvent | null = null;
    let resumed = false;
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "engine.message" && TURN_LINE.test(String(e.data.text ?? ""))) break;
      if (e.type === "game.resumed") resumed = true;
      if (e.seat !== seat) continue;
      if (e.type === "loop.detected" && !detected) detected = e;
      if (e.type === "loop.repeatable" && !repeatable && !resumed) repeatable = e;
    }
    if (!detected) return null;
    const steps = repeatable && Array.isArray(repeatable.data.steps) ? repeatable.data.steps.map(String) : null;
    return {
      seq: Math.max(detected.seq, repeatable?.seq ?? 0),
      label: String(detected.data.key_label ?? ""),
      repeats: Number(detected.data.repeats ?? 0),
      steps: steps && steps.length ? steps : null,
    };
  }, [events, seat]);
  // A "Repeat ×N" the driver is giving right now: from its "Repeating…" line
  // (`repeat`) to the line that says how it ended (`repeat_ended`). It lives
  // in the driver's memory and inside one turn, so a park or a turn line is
  // its end too, said or not.
  const repeating = useMemo<string | null>(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "game.resumed" || e.type === "game.parked" || e.type === "game.finished") return null;
      if (e.type !== "engine.message") continue;
      if (TURN_LINE.test(String(e.data.text ?? ""))) return null;
      if (e.seat !== seat) continue;
      if (e.data.repeat_ended) return null;
      if (e.data.repeat) return String(e.data.text ?? "Repeating the loop");
    }
    return null;
  }, [events, seat]);

  // The newest board.state for this seat, with what the engine sent along
  // with it: zone moves since the previous board (motion), the stack and
  // combat (every decision the engine asks carries a board, so these are
  // visible between this seat's own stops).
  const lastBoardEvent = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) if (events[i].type === "board.state" && (events[i].seat ?? seat) === seat) return events[i];
    return null;
  }, [events, seat]);
  // Each new board is folded from its delta (#76): check it is the one the
  // server wrote, by the digest the delta carries — loudly, in the console a
  // problem report captures. Never blocks the board.
  useEffect(() => {
    if (lastBoardEvent) void checkBoard(foldBoards(events).bySeq.get(lastBoardEvent.seq) ?? null, lastBoardEvent);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastBoardEvent]);
  // The stack, top first (older games recorded bare names — render those name-only).
  const stackItems = useMemo<StackItem[]>(() => {
    const raw = pending?.stack ?? ((lastBoardEvent?.data.stack as StackItem[] | undefined) ?? []);
    return raw.map((item) => (typeof item === "string" ? { name: item } : item));
  }, [pending, lastBoardEvent]);

  // Revealed and looked-at piles ride on board.state with the board (server: seat_loop.emit_board).
  const revealed = useMemo<RevealedPile[]>(() => (lastBoardEvent?.data.revealed as RevealedPile[] | undefined) ?? [], [lastBoardEvent]);
  const lookedAt = useMemo<RevealedPile[]>(() => (lastBoardEvent?.data.looked_at as RevealedPile[] | undefined) ?? [], [lastBoardEvent]);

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

  // What the table waits on when it isn't a person (docs/game-runtime.md
  // "Who the table waits on"): the engine's newest `engine.busy` — a CPU
  // thinking or the game being saved — until it says it's done or the next
  // question is asked. `since` is when that think or write started (ms).
  const busy = useMemo<{ kind: "cpu_think" | "snapshot"; seat: string | null; since: number } | null>(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "decision.requested" || e.type === "game.finished") return null;
      if (e.type === "engine.busy") {
        const kind = e.data.kind;
        if (kind !== "cpu_think" && kind !== "snapshot") return null;
        return { kind, seat: (e.data.seat as string | null) ?? null, since: e.ts * 1000 - Number(e.data.since_ms ?? 0) };
      }
    }
    return null;
  }, [events]);

  const finished = events.some((e) => e.type === "game.finished");
  const status = setupStatus(events);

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
      // "Auto-order" answers with the first trigger as `auto:N` — the option was `idx:N`.
      const id = String(e.data.choice).replace(/^auto:/, "idx:");
      const o = opts.find((x) => x.id === id);
      return o?.ref?.name ? [o.ref.name] : [];
    },
    [optionNamesByRequest],
  );

  return { rawBoard, labels, ids, seatLabel, mats, board, youName, youSeat, pausable, replaying, pending, holding, holdStopped, askingUndo, loopNotice, repeating, lastBoardEvent, stackItems, revealed, lookedAt, waitingOn, waitingSince, busy, finished, status, logNames };
}
