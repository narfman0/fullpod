import { useCallback, useEffect, useRef, useState } from "react";
import type { AccessToken, AdminUser, AIDeckSummary, FeatureFlag, Card, Deck, DeckCard, DeckSummary, GameEvent, GameSummary, HealthView, Me, MetricsView, OwnerAlert, Precon, Printing, ProblemReport, ServerMessage, ServerStatus, TableView, UsageSummary } from "./types";

async function jsonOrThrow(res: Response) {
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  return res.json();
}

export async function searchCards(q: string): Promise<Card[]> {
  if (!q.trim()) return [];
  const body = await jsonOrThrow(await fetch(`/api/cards/search?q=${encodeURIComponent(q)}`));
  return body.cards;
}

/** Exact-name lookup (the board only knows card names). */
export async function getCardByName(name: string): Promise<Card> {
  return jsonOrThrow(await fetch(`/api/cards/by-name/${encodeURIComponent(name)}`));
}

/** All printings of a card (lazily fetched from Scryfall server-side, cached). */
export async function getPrintings(oracleId: string): Promise<Printing[]> {
  return (await jsonOrThrow(await fetch(`/api/cards/${encodeURIComponent(oracleId)}/printings`))).printings;
}

export async function listDecks(): Promise<DeckSummary[]> {
  return (await jsonOrThrow(await fetch("/api/decks"))).decks;
}

export async function getDeck(deckId: string): Promise<Deck> {
  return jsonOrThrow(await fetch(`/api/decks/${deckId}`));
}

export async function saveDeck(payload: Partial<Deck> & { paste?: string }): Promise<Deck> {
  return jsonOrThrow(
    await fetch("/api/decks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  );
}

export async function parseDeckText(text: string): Promise<{ mainboard: DeckCard[]; commanders: string[]; unknown: string[] }> {
  return jsonOrThrow(await fetch("/api/decks/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) }));
}

export async function deleteDeck(deckId: string): Promise<void> {
  await fetch(`/api/decks/${deckId}`, { method: "DELETE" });
}

export async function listGames(limit = 20): Promise<GameSummary[]> {
  return (await jsonOrThrow(await fetch(`/api/games?limit=${limit}`))).games;
}

export class AuthRequired extends Error {}

export async function getMe(): Promise<Me | null> {
  const r = await fetch("/api/me");
  if (r.status === 401) return null;
  return jsonOrThrow(r);
}

export async function renameMe(name: string): Promise<void> {
  await jsonOrThrow(await fetch("/api/me", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }));
}

/** Magic-link request; with the open_signin flag the server signs the browser in directly (`signed_in`). */
export async function requestLink(email: string): Promise<{ ok: boolean; sent?: string; limited?: boolean; signed_in?: boolean }> {
  return jsonOrThrow(await fetch("/api/auth/request", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email }) }));
}

/** Password sign-in (additive; magic links remain account creation + reset). */
export async function signInPassword(email: string, password: string): Promise<void> {
  await jsonOrThrow(
    await fetch("/api/auth/password", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) }),
  );
}

/** Set/change ("" clears) the signed-in user's password; `current` required when one exists. */
export async function setPassword(password: string, current?: string): Promise<void> {
  await jsonOrThrow(
    await fetch("/api/me/password", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password, current }) }),
  );
}

export async function logout(): Promise<void> {
  await fetch("/api/auth/logout", { method: "POST" });
}

export const admin = {
  flags: async (): Promise<FeatureFlag[]> => (await jsonOrThrow(await fetch("/api/admin/flags"))).flags,
  setFlag: async (key: string, enabled: boolean): Promise<FeatureFlag> =>
    jsonOrThrow(await fetch(`/api/admin/flags/${encodeURIComponent(key)}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) })),
  allowlist: async (): Promise<string[]> => (await jsonOrThrow(await fetch("/api/admin/allowlist"))).emails,
  allow: async (email: string): Promise<string[]> =>
    (await jsonOrThrow(await fetch("/api/admin/allowlist", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email }) }))).emails,
  disallow: async (email: string): Promise<string[]> => (await jsonOrThrow(await fetch(`/api/admin/allowlist/${encodeURIComponent(email)}`, { method: "DELETE" }))).emails,
  pending: async (): Promise<{ links: { email: string; link: string; ts: number }[]; sender: string }> => jsonOrThrow(await fetch("/api/admin/pending-links")),
  users: async (): Promise<AdminUser[]> => (await jsonOrThrow(await fetch("/api/admin/users"))).users,
  requests: async (): Promise<{ email: string; ip: string; ts: number }[]> => (await jsonOrThrow(await fetch("/api/admin/requests"))).requests,
  setPlan: async (userId: string, plan: string): Promise<void> => {
    await jsonOrThrow(await fetch(`/api/admin/users/${encodeURIComponent(userId)}/plan`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ plan }) }));
  },
  // Health (docs/app-health.md)
  health: async (): Promise<HealthView> => jsonOrThrow(await fetch("/api/admin/health")),
  metrics: async (days = 14): Promise<MetricsView> => jsonOrThrow(await fetch(`/api/admin/metrics?days=${days}`)),
  alerts: async (): Promise<OwnerAlert[]> => (await jsonOrThrow(await fetch("/api/admin/alerts"))).alerts,
  reports: async (): Promise<ProblemReport[]> => (await jsonOrThrow(await fetch("/api/admin/reports"))).reports,
  report: async (reportId: string): Promise<ProblemReport & { events: unknown[]; pending: unknown[]; provenance: unknown; console: string[] }> =>
    jsonOrThrow(await fetch(`/api/admin/reports/${encodeURIComponent(reportId)}`)),
};

/** "Report a problem" / an idea (report.tsx): the server adds the events window,
 *  the pending decision and the game's provenance to what the sheet sends. */
export interface ReportPayload {
  game_id?: string;
  seat?: string | null;
  note: string;
  expected?: string;
  category?: string;
  cards?: string[];
  event_seq?: number;
  request_id?: string;
  kind?: string;
  context?: string;
  console?: string[];
}
/** The report lifecycle (docs/app-health.md "queue"): the reporter's side and the owner's. */
export const reports = {
  mine: async (): Promise<ProblemReport[]> => (await jsonOrThrow(await fetch("/api/reports/mine"))).reports,
  verify: async (id: string, worked: boolean, note?: string): Promise<ProblemReport> =>
    jsonOrThrow(await fetch(`/api/reports/${encodeURIComponent(id)}/verify`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ worked, note }) })),
  approve: async (id: string, ship: boolean): Promise<ProblemReport> =>
    jsonOrThrow(await fetch(`/api/reports/${encodeURIComponent(id)}/approve`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ship }) })),
  setState: async (id: string, state: string): Promise<ProblemReport> =>
    jsonOrThrow(await fetch(`/api/reports/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state }) })),
  note: async (id: string, text: string): Promise<ProblemReport> =>
    jsonOrThrow(await fetch(`/api/reports/${encodeURIComponent(id)}/notes`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) })),
};

/** Personal access tokens (docs/soft-launch-auth.md): scripts and CI as this account. */
export const tokens = {
  list: async (): Promise<AccessToken[]> => (await jsonOrThrow(await fetch("/api/auth/tokens"))).tokens,
  create: async (label: string): Promise<AccessToken & { token: string }> =>
    jsonOrThrow(await fetch("/api/auth/tokens", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label }) })),
  revoke: async (id: string): Promise<void> => {
    await jsonOrThrow(await fetch(`/api/auth/tokens/${encodeURIComponent(id)}`, { method: "DELETE" }));
  },
};

export async function reportProblem(payload: ReportPayload): Promise<{ id: string; game_id: string | null }> {
  return jsonOrThrow(
    await fetch("/api/reports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  );
}

export async function getStatus(): Promise<ServerStatus> {
  return jsonOrThrow(await fetch("/api/status"));
}

/** Pause = park a game to resume later (docs/save-resume.md). A game that
 *  can't be resumed is left instead; the response says which and why. */
export async function pauseGame(gameId: string): Promise<{ parked: boolean; why: string }> {
  const r = await fetch(`/api/games/${encodeURIComponent(gameId)}/pause`, { method: "POST" });
  return jsonOrThrow(r);
}

/** Resume a paused game (docs/save-resume.md): the server rebuilds it from
 *  its seed and record; the same game id keeps streaming. */
export async function resumeGame(gameId: string): Promise<{ game_id: string; replaying: number }> {
  const r = await fetch(`/api/games/${encodeURIComponent(gameId)}/resume`, { method: "POST" });
  return jsonOrThrow(r);
}

/** Is this game still running on the server? "gone" = the server doesn't
 *  have it (404) or it's over on disk; "unknown" = couldn't tell (the box may
 *  be booting behind the proxy — keep retrying). */
export async function gameLiveness(gameId: string): Promise<"running" | "gone" | "unknown"> {
  try {
    const r = await fetch(`/api/games/${encodeURIComponent(gameId)}`);
    if (r.status === 404) return "gone";
    if (!r.ok) return "unknown";
    const info = (await r.json()) as { status?: string };
    return info.status === "running" ? "running" : "gone";
  } catch {
    return "unknown";
  }
}

export async function getGameEvents(gameId: string): Promise<GameEvent[]> {
  return (await jsonOrThrow(await fetch(`/api/games/${gameId}/events`))).events;
}

export async function deleteHistory(gameId: string): Promise<void> {
  await jsonOrThrow(await fetch(`/api/games/${gameId}/history`, { method: "DELETE" }));
}

export async function getUsage(): Promise<UsageSummary> {
  return jsonOrThrow(await fetch("/api/usage"));
}

export async function listPrecons(): Promise<Precon[]> {
  return (await jsonOrThrow(await fetch("/api/precons"))).precons;
}

export async function listAIDecks(): Promise<AIDeckSummary[]> {
  return (await jsonOrThrow(await fetch("/api/ai-decks"))).decks;
}

/** Generate one AI deck at a bracket (~45s: draft + gameplan). Persisted server-side. */
export async function generateAIDeck(bracket: number, commander?: string): Promise<AIDeckSummary> {
  return jsonOrThrow(
    await fetch("/api/ai-decks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bracket, commander: commander || undefined }),
    }),
  );
}

export async function deleteAIDeck(deckId: string): Promise<void> {
  await fetch(`/api/ai-decks/${deckId}`, { method: "DELETE" });
}

export async function createGame(config: Record<string, unknown> = {}): Promise<string> {
  const body = await jsonOrThrow(
    await fetch("/api/games", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    }),
  );
  return body.game_id;
}

/** Leave = stop: the server kills the AI pilot and engine processes for this game. */
export async function abortGame(gameId: string): Promise<void> {
  await fetch(`/api/games/${gameId}`, { method: "DELETE" });
}

/** open = live; reconnecting = dropped (backgrounded phone, flaky wifi) and retrying;
 *  gone = the server no longer has this game (it restarted) — nothing to retry. */
export type ConnectionState = "connecting" | "open" | "reconnecting" | "gone";

/** Subscribe to a game's event stream; returns events, connection state, and a sender. */
export function useGameSocket(gameId: string | null) {
  const [events, setEvents] = useState<GameEvent[]>([]);
  const [connection, setConnection] = useState<ConnectionState>("connecting");
  // Which seat this browser plays (null = spectator); the server says on connect.
  const [mySeat, setMySeat] = useState<string | null | undefined>(undefined);
  const [humanSeats, setHumanSeats] = useState<string[]>(["You"]);
  const socketRef = useRef<WebSocket | null>(null);
  const lastSeqRef = useRef<number>(-1);
  const finishedRef = useRef(false);
  const [gone, setGone] = useState<string | null>(null);

  useEffect(() => {
    if (gameId === null) return;
    let disposed = false;
    let socket: WebSocket;
    let backoff = 1500;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let heartbeat: ReturnType<typeof setInterval> | null = null;
    let lastPong = 0;
    let closeStreak = 0; // consecutive closes without an open in between

    const stopHeartbeat = () => {
      if (heartbeat) clearInterval(heartbeat);
      heartbeat = null;
    };
    const connect = () => {
      retry = null;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const since = lastSeqRef.current + 1;
      socket = new WebSocket(`${proto}://${location.host}/ws/games/${gameId}?since=${since}`);
      socketRef.current = socket;
      setConnection((c) => (c === "open" || c === "connecting" ? "connecting" : "reconnecting"));
      socket.onopen = () => {
        backoff = 1500;
        closeStreak = 0;
        lastPong = Date.now();
        setConnection("open");
        // Mobile radios drop sockets silently: ping every 15 s and treat two
        // missed pongs as dead so we reconnect instead of looking "open".
        stopHeartbeat();
        heartbeat = setInterval(() => {
          if (socket.readyState !== WebSocket.OPEN) return;
          if (Date.now() - lastPong > 40000) {
            socket.close();
            return;
          }
          socket.send(JSON.stringify({ type: "ping" }));
        }, 15000);
      };
      socket.onmessage = (raw) => {
        const msg = JSON.parse(raw.data) as ServerMessage;
        if (msg.type === "pong") {
          lastPong = Date.now();
          return;
        }
        if (msg.type === "seat") {
          setMySeat(msg.seat);
          setHumanSeats(msg.human_seats);
          return;
        }
        if (msg.type === "event") {
          lastSeqRef.current = msg.event.seq;
          if (msg.event.type === "game.finished") finishedRef.current = true;
          setEvents((prev) =>
            prev.length && prev[prev.length - 1].seq >= msg.event.seq ? prev : [...prev, msg.event],
          );
        }
      };
      socket.onclose = (ev) => {
        stopHeartbeat();
        if (disposed) return;
        // 4004: the server doesn't have this game any more (it restarted, or the
        // game was cleaned up). Retrying can't help — say so instead of "closed".
        const lost = "The server restarted while you were away, so this game can't continue — it's in History.";
        if (ev.code === 4004 || ev.code === 4403 || ev.code === 4401) {
          setGone(ev.code === 4004 ? lost : ev.code === 4401 ? "You were signed out — sign in again from the lobby." : "You're not seated at this game.");
          setConnection("gone");
          return;
        }
        // A finished game is not coming back either.
        if (finishedRef.current) {
          setConnection("gone");
          return;
        }
        setConnection("reconnecting");
        // Second drop in a row: ask the REST side whether the game still
        // exists before retrying more. A proxy or a cold-starting box can turn
        // a refusal into a bare 1006, and a bare 1006 must not mean "retry
        // forever" when the game is gone.
        const failures = ++closeStreak;
        retry = setTimeout(async () => {
          if (failures >= 2) {
            const alive = await gameLiveness(gameId);
            if (disposed) return;
            if (alive === "gone") {
              setGone(lost);
              setConnection("gone");
              return;
            }
          }
          connect();
        }, backoff);
        backoff = Math.min(backoff * 2, 15000);
      };
    };
    // Coming back to the tab: reconnect right away instead of waiting out the backoff.
    const onVisible = () => {
      if (document.visibilityState !== "visible" || disposed || finishedRef.current) return;
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: "ping" }));
        return;
      }
      if (retry) {
        clearTimeout(retry);
        backoff = 1500;
        connect();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    connect();
    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
      stopHeartbeat();
      if (retry) clearTimeout(retry);
      socket.close();
    };
  }, [gameId]);

  const sendDecision = useCallback((requestId: string, choice: string) => {
    socketRef.current?.send(JSON.stringify({ type: "decision", request_id: requestId, choice }));
  }, []);

  /** Priority stops: full_control=true asks at every window; false = smart stops. */
  const sendStops = useCallback((fullControl: boolean) => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "stops", full_control: fullControl }));
  }, []);

  /** Undo: roll back to the start of this turn (0) or the previous one (1). Needs a pending decision. */
  const sendUndo = useCallback((turns: number) => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "undo", turns }));
  }, []);

  return { events, connection, gone, sendDecision, sendStops, sendUndo, mySeat, humanSeats };
}

// ---- tables (pods) ----
const post = (url: string, body?: unknown) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export const tables = {
  mine: async (): Promise<TableView[]> => (await jsonOrThrow(await fetch("/api/tables"))).tables,
  create: async (name: string, seats: number): Promise<TableView> => jsonOrThrow(await post("/api/tables", { name, seats })),
  get: async (code: string): Promise<TableView> => jsonOrThrow(await fetch(`/api/tables/${encodeURIComponent(code)}`)),
  join: async (code: string, name: string): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/join`, { name })),
  leave: async (code: string): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/leave`)),
  seat: async (code: string, deck: unknown, name?: string): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/seat`, { deck, name })),
  ready: async (code: string, ready: boolean): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/ready`, { ready })),
  addAI: async (code: string, cpu: boolean, deck?: unknown): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/ai`, { cpu, deck })),
  removeSeat: async (code: string, seat: string): Promise<TableView> => jsonOrThrow(await fetch(`/api/tables/${encodeURIComponent(code)}/seats/${seat}`, { method: "DELETE" })),
  resize: async (code: string, size: number): Promise<TableView> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/size`, { size })),
  start: async (code: string): Promise<TableView & { game_id: string }> => jsonOrThrow(await post(`/api/tables/${encodeURIComponent(code)}/start`)),
};

/** Live table view over the table websocket (falls back to polling if it closes). */
export function useTable(code: string | null) {
  const [table, setTable] = useState<TableView | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!code) return;
    let disposed = false;
    let socket: WebSocket | null = null;
    let poll: ReturnType<typeof setInterval> | null = null;
    const refresh = () => tables.get(code).then((t) => !disposed && setTable(t)).catch((e) => !disposed && setError(String(e)));
    void refresh();
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${proto}://${location.host}/ws/tables/${encodeURIComponent(code)}`);
      socket.onmessage = (raw) => {
        const msg = JSON.parse(raw.data);
        if (msg.type === "table") setTable(msg.table);
      };
      socket.onclose = () => {
        if (disposed) return;
        if (!poll) poll = setInterval(refresh, 3000);
      };
    };
    connect();
    return () => {
      disposed = true;
      socket?.close();
      if (poll) clearInterval(poll);
    };
  }, [code]);
  return { table, error, refresh: () => code && tables.get(code).then(setTable) };
}
