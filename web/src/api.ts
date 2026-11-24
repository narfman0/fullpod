import { useCallback, useEffect, useRef, useState } from "react";
import type { AccessToken, AdminUser, CreditAccount, CreditEntry, Credits, AIDeckRecord, AIDeckSummary, ChangelogEntry, ChatRefusal, FeatureFlag, Card, Deck, DeckGameplan, DeckSave, DeckSummary, GameCreate, GameEvent, GameInfo, Games, GameSummary, HealthView, MatPrefs, Me, MetricsView, OwnerAlert, ParsedDeck, PassUntilKind, People, Person, Plans, MyReview, OpenTable, PersonGames, Precon, PreconDeck, Printing, ProblemReport, Review, ServerMessage, ServerStatus, Spectate, Strengthen, TableRules, TableView, TokenArt, TokenArtChoice, TokenArtOverrides, UsageSummary, Visibility } from "./types";

async function jsonOrThrow(res: Response) {
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  return res.json();
}

/** One place for method/headers/body: every call below is `get`, `post`, `patch` or `del`. */
const get = <T,>(url: string): Promise<T> => fetch(url).then(jsonOrThrow);
const post = <T,>(url: string, body?: unknown): Promise<T> =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) }).then(jsonOrThrow);
const patch = <T,>(url: string, body: unknown): Promise<T> =>
  fetch(url, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(jsonOrThrow);
const del = <T,>(url: string): Promise<T> => fetch(url, { method: "DELETE" }).then(jsonOrThrow);
const q = encodeURIComponent;

export async function searchCards(text: string): Promise<Card[]> {
  if (!text.trim()) return [];
  return (await get<{ cards: Card[] }>(`/api/cards/search?q=${q(text)}`)).cards;
}

/** Exact-name lookup (the board only knows card names). */
export async function getCardByName(name: string): Promise<Card> {
  return get(`/api/cards/by-name/${q(name)}`);
}

/** Every English printing of a card, the default art first (out of the card index; no Scryfall call). */
export async function getPrintings(oracleId: string): Promise<Printing[]> {
  return (await get<{ printings: Printing[] }>(`/api/cards/${q(oracleId)}/printings`)).printings;
}

export async function listDecks(): Promise<DeckSummary[]> {
  return (await get<{ decks: DeckSummary[] }>("/api/decks")).decks;
}

export async function getDeck(deckId: string): Promise<Deck> {
  return get(`/api/decks/${deckId}`);
}

export async function saveDeck(payload: DeckSave): Promise<Deck> {
  return post("/api/decks", payload);
}

export async function parseDeckText(text: string): Promise<ParsedDeck> {
  return post("/api/decks/parse", { text });
}

export async function deleteDeck(deckId: string): Promise<void> {
  await fetch(`/api/decks/${deckId}`, { method: "DELETE" });
}

/** Set the Moxfield deck this list is maintained on (its URL or bare public
 *  id), so the deck's page can link out to it; an empty `url` unlinks. Nothing
 *  is ever fetched from there (`docs/decks.md "The Moxfield link"`). */
export async function linkMoxfield(deckId: string, url: string): Promise<Deck> {
  return post(`/api/decks/${q(deckId)}/moxfield`, { url });
}

/** A token's art by signature (name + power/toughness): the system default
 *  (oldest Scryfall print) plus every print, for an override picker. Public,
 *  like `getCardByName` — no account needed (`docs/decks.md "Token art"`). */
export async function getTokenArt(name: string, power?: string, toughness?: string): Promise<TokenArt> {
  const params = new URLSearchParams({ name, ...(power ? { power } : {}), ...(toughness ? { toughness } : {}) });
  return get(`/api/tokens/art?${params}`);
}

/** This account's standing pick for a token; `choice: null` clears it back
 *  to the system default. A deck's own override wins over it. */
export async function setMyTokenArt(signature: string, choice: TokenArtChoice | null): Promise<TokenArtOverrides> {
  return post("/api/me/token-art", { signature, choice });
}

/** Write the model's gameplan for this deck onto it (`docs/decks.md`
 *  "Gameplan"): the same call and cache an AI seat uses, so a list that
 *  already has a plan is free and a new list is one model call charged to
 *  you. Replaces the plan the deck carried; the builder asks first. */
export async function generateGameplan(deckId: string): Promise<DeckGameplan> {
  return post(`/api/decks/${q(deckId)}/gameplan`);
}

/** This deck's pick for a token it makes; wins over the player default. */
export async function setDeckTokenArt(deckId: string, signature: string, choice: TokenArtChoice | null): Promise<TokenArtOverrides> {
  return post(`/api/decks/${q(deckId)}/token-art`, { signature, choice });
}

/** Your games (created or sat at). `all` — owner only — every game on the box. */
export async function listGames(limit = 20, all = false): Promise<GameSummary[]> {
  return (await get<{ games: GameSummary[] }>(`/api/games?limit=${limit}${all ? "&all=1" : ""}`)).games;
}

/** History's query: a page of your games, searched and filtered (docs/api.md
 *  `GET /api/games`). `cursor` is the previous page's `next`. */
export type GamesQuery = {
  limit?: number;
  all?: boolean;
  cursor?: string | null;
  q?: string;
  result?: string;
  format?: string;
  since?: string;
  until?: string;
  person?: string;
};

export async function listGamesPage(query: GamesQuery = {}): Promise<Games> {
  const p = new URLSearchParams();
  if (query.limit) p.set("limit", String(query.limit));
  if (query.all) p.set("all", "1");
  for (const k of ["cursor", "q", "result", "format", "since", "until", "person"] as const) {
    const v = query[k];
    if (v) p.set(k, v);
  }
  return get(`/api/games?${p.toString()}`);
}

export class AuthRequired extends Error {}

export async function getMe(): Promise<Me | null> {
  const r = await fetch("/api/me");
  if (r.status === 401) return null;
  return jsonOrThrow(r);
}

export async function renameMe(name: string): Promise<void> {
  await post("/api/me", { name });
}

/** Your playmats (docs/board-ui.md "Playmats"): the whole record, replaced. */
export async function setMyMats(mats: MatPrefs): Promise<MatPrefs> {
  return (await post<{ mats: MatPrefs }>("/api/me/mats", mats)).mats;
}

/** Magic-link request; with the open_signin flag the server signs the browser in directly (`signed_in`). */
export async function requestLink(email: string): Promise<{ ok: boolean; sent?: string; limited?: boolean; signed_in?: boolean }> {
  return post("/api/auth/request", { email });
}

/** Password sign-in (additive; magic links remain account creation + reset). */
export async function signInPassword(email: string, password: string): Promise<void> {
  await post("/api/auth/password", { email, password });
}

/** Set/change ("" clears) the signed-in user's password; `current` required when one exists. */
export async function setPassword(password: string, current?: string): Promise<void> {
  await post("/api/me/password", { password, current });
}

export async function logout(): Promise<void> {
  await fetch("/api/auth/logout", { method: "POST" });
}

export const admin = {
  flags: async (): Promise<FeatureFlag[]> => (await get<{ flags: FeatureFlag[] }>("/api/admin/flags")).flags,
  setFlag: async (key: string, value: boolean | string): Promise<FeatureFlag> =>
    post(`/api/admin/flags/${q(key)}`, typeof value === "boolean" ? { enabled: value } : { value }),
  allowlist: async (): Promise<string[]> => (await get<{ emails: string[] }>("/api/admin/allowlist")).emails,
  allow: async (email: string): Promise<string[]> =>
    (await post<{ emails: string[] }>("/api/admin/allowlist", { email })).emails,
  disallow: async (email: string): Promise<string[]> => (await del<{ emails: string[] }>(`/api/admin/allowlist/${q(email)}`)).emails,
  pending: async (): Promise<{ links: { email: string; link: string; ts: number }[]; sender: string }> => get("/api/admin/pending-links"),
  users: async (): Promise<AdminUser[]> => (await get<{ users: AdminUser[] }>("/api/admin/users")).users,
  requests: async (): Promise<{ email: string; ip: string; ts: number }[]> => (await get<{ requests: { email: string; ip: string; ts: number }[] }>("/api/admin/requests")).requests,
  setPlan: async (userId: string, plan: string): Promise<void> => {
    await post(`/api/admin/users/${q(userId)}/plan`, { plan });
  },
  setRole: async (userId: string, role: string): Promise<void> => {
    await post(`/api/admin/users/${q(userId)}/role`, { role });
  },
  // Credits (docs/credits.md): the same grants the CLI posts.
  credits: async (): Promise<CreditAccount[]> => (await get<{ accounts: CreditAccount[] }>("/api/admin/credits")).accounts,
  grant: async (userId: string, usd: number, reason = "grant", note = ""): Promise<{ account: CreditAccount; entries: CreditEntry[] }> =>
    post(`/api/admin/credits/${q(userId)}`, { usd, reason, note }),
  // Health (docs/app-health.md)
  health: async (): Promise<HealthView> => get("/api/admin/health"),
  metrics: async (days = 14): Promise<MetricsView> => get(`/api/admin/metrics?days=${days}`),
  alerts: async (): Promise<OwnerAlert[]> => (await get<{ alerts: OwnerAlert[] }>("/api/admin/alerts")).alerts,
  reports: async (): Promise<ProblemReport[]> => (await get<{ reports: ProblemReport[] }>("/api/admin/reports")).reports,
  report: async (reportId: string): Promise<ProblemReport & { events: unknown[]; pending: unknown[]; provenance: unknown; console: string[] }> =>
    get(`/api/admin/reports/${q(reportId)}`),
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
  mine: async (): Promise<ProblemReport[]> => (await get<{ reports: ProblemReport[] }>("/api/reports/mine")).reports,
  verify: async (id: string, worked: boolean, note?: string): Promise<ProblemReport> =>
    post(`/api/reports/${q(id)}/verify`, { worked, note }),
  setState: async (id: string, state: string): Promise<ProblemReport> =>
    patch(`/api/reports/${q(id)}`, { state }),
  note: async (id: string, text: string): Promise<ProblemReport> =>
    post(`/api/reports/${q(id)}/notes`, { text }),
  /** Whether closing one of your reports emails you what was done (on by default). */
  setEmails: async (enabled: boolean): Promise<boolean> =>
    (await post<{ report_emails: boolean }>("/api/me/report-emails", { enabled })).report_emails,
};

/** Personal access tokens (docs/soft-launch-auth.md): scripts and CI as this account. */
export const tokens = {
  list: async (): Promise<AccessToken[]> => (await get<{ tokens: AccessToken[] }>("/api/auth/tokens")).tokens,
  create: async (label: string): Promise<AccessToken & { token: string }> =>
    post("/api/auth/tokens", { label }),
  revoke: async (id: string): Promise<void> => {
    await del(`/api/auth/tokens/${q(id)}`);
  },
};

export async function reportProblem(payload: ReportPayload): Promise<{ id: string; game_id: string | null }> {
  return post("/api/reports", payload);
}

export async function getStatus(): Promise<ServerStatus> {
  return get("/api/status");
}

/** Release notes, newest first (`docs/changelog.md`) — fetched once, not on the status poll. */
export async function getChangelog(): Promise<ChangelogEntry[]> {
  return (await get<{ entries: ChangelogEntry[] }>("/api/changelog")).entries;
}

/** Pause = park a game to resume later (docs/save-resume.md). A game that
 *  can't be resumed is left instead; the response says which and why. */
export async function pauseGame(gameId: string): Promise<{ parked: boolean; why: string }> {
  return post(`/api/games/${q(gameId)}/pause`);
}

/** Resume a paused game (docs/save-resume.md): the server rebuilds it from
 *  its seed and record; the same game id keeps streaming. */
/** `opponent: "llm"` hands an XMage-AI seat to an AI pilot at a saved-board resume (docs/save-resume.md "Snapshots"). */
export async function resumeGame(gameId: string, opponent?: "llm"): Promise<{ game_id: string; replaying: number; from_snapshot: boolean }> {
  return post(`/api/games/${q(gameId)}/resume${opponent ? `?opponent=${opponent}` : ""}`);
}

/** What became of a game whose socket the server won't hold — what the board
 *  asks after a promotion (docs/game-runtime.md "A promotion parks live
 *  games"). "resumable" = parked and ours to pick up; "gone" = it really
 *  ended, with the reason; "unknown" = we couldn't tell (the box may be
 *  booting behind the proxy — keep asking). */
export type GameStanding = { kind: "running" | "resumable" | "unknown" } | { kind: "gone"; why: string };

export async function gameStanding(gameId: string): Promise<GameStanding> {
  let r: Response;
  try {
    r = await fetch(`/api/games/${q(gameId)}`);
  } catch {
    return { kind: "unknown" };
  }
  if (r.status === 404) return { kind: "gone", why: "The server no longer has this game — it's in History." };
  if (!r.ok) return { kind: "unknown" };
  let info: GameInfo;
  try {
    info = (await r.json()) as GameInfo;
  } catch {
    return { kind: "unknown" };
  }
  if (info.status === "running") return { kind: "running" };
  if (info.status === "paused") return info.resume.resumable ? { kind: "resumable" } : { kind: "gone", why: info.resume.why };
  return { kind: "gone", why: info.result ? `Game over: ${info.result}` : "This game is over." };
}

/** Pick a parked game up from the board itself. Anything but a clean start is
 *  "ask again" — a 409 (another seat resumed it first, which is the rejoin
 *  path, or it can never be resumed), a 500 while the engine is still
 *  booting: `gameStanding` is what decides, so this never reads a message to
 *  know what happened. */
export async function resumeFromBoard(gameId: string): Promise<boolean> {
  try {
    const r = await fetch(`/api/games/${q(gameId)}/resume`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    return r.ok;
  } catch {
    return false;
  }
}

/** A game's stream, boards as deltas to fold (`boardFold.ts`; an older
 *  record's full boards come re-encoded). `boards: false` leaves them out
 *  (each board.state carries `board_ref` instead, for `/board?at=`). */
export async function getGameEvents(gameId: string, opts: { boards?: boolean; since?: number } = {}): Promise<GameEvent[]> {
  return (await get<{ events: GameEvent[] }>(`/api/games/${gameId}/events${eventsQuery(opts)}`)).events;
}

/** `since` = only events from that seq on (the live tail, docs/spectate.md). */
function eventsQuery(opts: { boards?: boolean; since?: number }): string {
  const q = new URLSearchParams();
  if (opts.boards === false) q.set("boards", "0");
  if (opts.since) q.set("since", String(opts.since));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** Seats, status, turn, last seq — and `live`, which the viewer polls while true. */
export async function getGameInfo(gameId: string, share = false): Promise<GameInfo> {
  return get(`/api/${share ? "share/" : ""}games/${gameId}`);
}

/** The same read, no account required — a public game's share link
 *  (docs/share-replays.md "Share links"). 404s exactly like the authenticated route
 *  does for a private game. */
export async function getSharedGameEvents(gameId: string, opts: { boards?: boolean; since?: number } = {}): Promise<GameEvent[]> {
  return (await get<{ events: GameEvent[] }>(`/api/share/games/${gameId}/events${eventsQuery(opts)}`)).events;
}

export async function deleteHistory(gameId: string): Promise<void> {
  await del(`/api/games/${gameId}/history`);
}

/** A finished game's review for a seat (docs/game-review.md): the cached one (404 = none yet),
 *  or ask for one — a Sonnet call charged to you; 409 while the game runs, 403 for a watcher. */
export async function getReview(gameId: string, seat?: string): Promise<Review | null> {
  const r = await fetch(`/api/games/${gameId}/review${seat ? `?seat=${q(seat)}` : ""}`);
  if (r.status === 404) return null;
  return jsonOrThrow(r);
}

export async function requestReview(gameId: string, seat?: string): Promise<Review> {
  return post(`/api/games/${gameId}/review`, seat ? { seat } : {});
}

/** The newest strengthen report about this deck as it now stands, or null —
 *  never generates, never spends (`docs/deck-strengthen.md`). */
export async function getStrengthen(deckId: string): Promise<Strengthen | null> {
  const r = await fetch(`/api/decks/${q(deckId)}/strengthen`);
  if (r.status === 404) return null;
  return jsonOrThrow(r);
}

/** Ask for one: the cached report, or one Opus call charged to you. The deck
 *  is never edited by this — the swaps are advice you apply in the builder. */
export async function requestStrengthen(deckId: string, goal = "", bracket?: number): Promise<Strengthen> {
  return post(`/api/decks/${q(deckId)}/strengthen`, { goal, ...(bracket ? { bracket } : {}) });
}

/** Every review you paid for, newest first — kept with the account whatever happens to the game's logs. */
export async function myReviews(): Promise<MyReview[]> {
  return (await get<{ reviews: MyReview[] }>("/api/me/reviews")).reviews;
}

/** The plans sheet (docs/plans.md): each plan, what it grants, and whether Patreon is set up. */
export async function getPlans(): Promise<Plans> {
  return get("/api/plans");
}

/** The Patreon link (docs/patreon.md): `link` answers with Patreon's consent
 *  page to send the browser to; the callback lands back on `#account`. */
export const patreon = {
  link: async (): Promise<string> => (await post<{ url: string }>("/api/patreon/link", {})).url,
  unlink: async (): Promise<void> => {
    await post("/api/patreon/unlink", {});
  },
};

/** Your balance and your own credits ledger (docs/credits.md). */
export async function myCredits(): Promise<{ credits: Credits; entries: CreditEntry[] }> {
  return get("/api/me/credits");
}

/** The Spectate tab: public games running now, and the public ones that finished recently. */
export async function getSpectate(limit = 20): Promise<Spectate> {
  return get(`/api/spectate?limit=${limit}`);
}

export async function getUsage(): Promise<UsageSummary> {
  return get("/api/usage");
}

export async function listPrecons(): Promise<Precon[]> {
  return (await get<{ precons: Precon[] }>("/api/precons")).precons;
}

/** Every opponent deck a seat can be given: the curated golden decks from the
 *  repo (`golden: true`) first, then what was generated while generation was a
 *  panel here (docs/golden-decks.md). New decks come from the authoring CLI and
 *  a commit, never from the product. */
export async function listAIDecks(): Promise<AIDeckSummary[]> {
  return (await get<{ decks: AIDeckSummary[] }>("/api/ai-decks")).decks;
}

/** One bundled precon in the deck shape, for the deckbuilder's read-only view
 *  (docs/decks.md "Opening a deck read-only"). */
export async function getPrecon(preconId: string): Promise<PreconDeck> {
  return get(`/api/precons/${q(preconId)}`);
}

/** One generated deck's full record (its card list, archetype, bracket estimate). */
export async function getAIDeck(deckId: string): Promise<AIDeckRecord> {
  return get(`/api/ai-decks/${q(deckId)}`);
}

/** No `deleteAIDeck`: an opponent deck is a shared registry entry, and the
 *  registry is the repo. One leaves the pool the way it arrived — in a commit
 *  (docs/golden-decks.md). */

export async function createGame(config: GameCreate): Promise<string> {
  return (await post<{ game_id: string }>("/api/games", config)).game_id;
}

/** The host makes a game public or private, live or from History (docs/multiplayer-pods.md). */
export async function setGameVisibility(gameId: string, visibility: Visibility): Promise<{ visibility: Visibility }> {
  return post(`/api/games/${q(gameId)}/visibility`, { visibility });
}

/** The host changes how long the table's XMage-AI seats think, mid-game
 *  (docs/ai-opponents.md "CPU speed"); the stream records it as `rules.changed`. */
export async function setCpuSpeed(gameId: string, cpu_speed: TableRules["cpu_speed"]): Promise<{ cpu_speed: TableRules["cpu_speed"]; seats: number }> {
  return post(`/api/games/${q(gameId)}/cpu-speed`, { cpu_speed });
}

/** The host skips a present-but-idle seat's decision (safe default); the table is told. */
export async function skipSeat(gameId: string, seat: string): Promise<{ skipped: string[] }> {
  return post(`/api/games/${q(gameId)}/skip`, { seat });
}

/** Concede your seat: the engine records the loss; the game ends (solo) or
 *  goes on for the rest of the table. Leaving is not this — going back to
 *  the lobby keeps the seat for a Rejoin from History. */
export async function concedeGame(gameId: string): Promise<{ game_id: string; seat: string }> {
  return post(`/api/games/${q(gameId)}/concede`);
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
  // The same, readable from the socket's own callbacks: a watcher never posts
  // a resume (only the people playing can pick a parked game up).
  const seatRef = useRef<string | null | undefined>(undefined);
  const [humanSeats, setHumanSeats] = useState<string[]>(["You"]);
  // Seconds before an unanswered seat is "taking a while" (FULLPOD_IDLE_SEAT_S; the hello carries it).
  const [idleSeatS, setIdleSeatS] = useState<number>(300);
  const socketRef = useRef<WebSocket | null>(null);
  const lastSeqRef = useRef<number>(-1);
  // Chat (docs/game-runtime.md "Player chat"): the line we last sent, and the
  // server's refusal of one. A refused line goes back to the composer rather
  // than vanishing — the rate limit is easy to hit and the text is the player's.
  const lastChatRef = useRef<string>("");
  const [chatRefused, setChatRefused] = useState<ChatRefusal | null>(null);
  // Where the record stood when we first connected: everything up to it was
  // already said before this browser arrived (the hello says so).
  const [arrivedSeq, setArrivedSeq] = useState<number | null>(null);
  const finishedRef = useRef(false);
  const [gone, setGone] = useState<string | null>(null);
  // Why the board is waiting rather than playing, while it picks a parked game
  // back up (docs/game-runtime.md "A promotion parks live games"). Null once
  // the socket is open again; the replay's own progress takes it from there.
  const [recovering, setRecovering] = useState<string | null>(null);
  // What the last thing we sent came back as, if it was refused: the socket's
  // own `{"type": "error"}` and our "not connected" both land here, and the
  // decision panel shows it. Cleared by the next answer that goes out.
  const [sendError, setSendError] = useState<string | null>(null);

  useEffect(() => {
    if (gameId === null) return;
    let disposed = false;
    let socket: WebSocket;
    let backoff = 1500;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let heartbeat: ReturnType<typeof setInterval> | null = null;
    let lastPong = 0;
    let closeStreak = 0; // consecutive closes without an open in between
    const recoveringRef = { current: false }; // a recovery is in flight: nothing else connects

    const stopHeartbeat = () => {
      if (heartbeat) clearInterval(heartbeat);
      heartbeat = null;
    };
    /** The board's own recovery, after the socket closed and the server turns
     *  out not to have the game: a promotion parked it on its way down
     *  (docs/game-runtime.md "A promotion parks live games"), so post the
     *  resume ourselves and follow the replay. Resolves true when it is worth
     *  connecting again (it is running, or we just started it), false when the
     *  game really is gone — `gone` then carries the reason. It keeps asking
     *  through the engine's boot (a minute or two on the box) rather than
     *  giving up, and says what it is waiting for meanwhile. */
    const recover = async (): Promise<boolean> => {
      for (;;) {
        const standing = await gameStanding(gameId);
        if (disposed) return false;
        if (standing.kind === "running") return true; // another seat resumed it first: rejoin
        if (standing.kind === "gone") {
          setGone(standing.why);
          setConnection("gone");
          setRecovering(null);
          return false;
        }
        if (standing.kind === "resumable") {
          if (seatRef.current === null) {
            // A watcher: the seats resume the game, and until one does there
            // is nothing here to wait for.
            setGone("This game is paused — it comes back when one of its players resumes it.");
            setConnection("gone");
            setRecovering(null);
            return false;
          }
          setRecovering("Server update in progress — picking the game up where it left off…");
          if (await resumeFromBoard(gameId)) {
            if (disposed) return false;
            setRecovering("Catching up on the game so far…");
            return true;
          }
          setRecovering("Server update in progress — waiting for the engine to come up…");
        } else {
          setRecovering("Server update in progress — waiting for the server to come back…");
        }
        await new Promise((r) => setTimeout(r, 3000));
        if (disposed) return false;
      }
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
        setRecovering(null);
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
          seatRef.current = msg.seat;
          setHumanSeats(msg.human_seats);
          if (typeof msg.idle_seat_s === "number" && msg.idle_seat_s > 0) setIdleSeatS(msg.idle_seat_s);
          // Only the first connect: a reconnect's hello stands past what was
          // said while we were away, which is exactly what is unread.
          const head = msg.last_seq;
          if (typeof head === "number") setArrivedSeq((s) => (s === null ? head : s));
          return;
        }
        if (msg.type === "error") {
          // A refusal names the message it refuses (`kind`), so it is shown
          // where that message was written: a chat line goes back to the
          // composer with its reason, and the rest (no hold armed, undo
          // without a pending decision) to the decision panel — never on the
          // floor.
          if (msg.kind === "chat") setChatRefused({ message: msg.message, text: lastChatRef.current });
          else setSendError(msg.message);
          return;
        }
        if (msg.type === "board.sync") {
          // A seat's board from before `since`, whole: the base its deltas
          // fold onto (#76). Only a client with nothing yet takes it (one with
          // the stream so far has the base already); it rides as a full-board
          // event, which a fold reads as "replace", and is no part of the
          // record (`lastSeqRef` stays where the socket asked from).
          const sync: GameEvent = { seq: msg.seq, ts: 0, type: "board.state", ...(msg.seat ? { seat: msg.seat } : {}), data: { board: msg.board, sync: true } };
          setEvents((prev) => (prev.every((e) => e.data.sync) && (prev.at(-1)?.seq ?? -1) < msg.seq ? [...prev, sync] : prev));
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
        if (ev.code === 4403 || ev.code === 4401) {
          setGone(ev.code === 4401 ? "You were signed out — sign in again from the lobby." : "You're not seated at this game.");
          setConnection("gone");
          return;
        }
        // A finished game is not coming back either.
        if (finishedRef.current) {
          setConnection("gone");
          return;
        }
        setConnection("reconnecting");
        // 4004: the server hasn't got this game. That is what a promotion
        // looks like from in here — the box parked it on the way down and the
        // new one has not been asked for it yet — so `recover` picks it up
        // rather than the board giving up on it. A second drop in a row means
        // the same question: a proxy or a cold-starting box turns a refusal
        // into a bare 1006, and a bare 1006 must not mean "retry forever"
        // when the game is really gone.
        const failures = ++closeStreak;
        const ask = ev.code === 4004 || failures >= 2;
        retry = setTimeout(async () => {
          retry = null;
          if (ask) {
            // A recovery can run for minutes; nothing else may open a socket
            // (the tab coming back to the foreground) while it does.
            recoveringRef.current = true;
            const go = await recover();
            recoveringRef.current = false;
            if (!go) return;
          }
          if (disposed) return;
          connect();
        }, backoff);
        backoff = Math.min(backoff * 2, 15000);
      };
    };
    // Coming back to the tab: reconnect right away instead of waiting out the backoff.
    const onVisible = () => {
      if (document.visibilityState !== "visible" || disposed || finishedRef.current || recoveringRef.current) return;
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

  // A decision sent while the socket is reconnecting used to throw
  // ("still in CONNECTING state") and vanish — a cast that never happened
  // (a report on 2026-09-16). Say so instead; the decision stays pending.
  const sendDecision = useCallback((requestId: string, choice: string): boolean => {
    const s = socketRef.current;
    if (!s || s.readyState !== WebSocket.OPEN) {
      setSendError("Not connected right now — your answer wasn't sent. Try again in a moment.");
      return false;
    }
    setSendError(null);
    s.send(JSON.stringify({ type: "decision", request_id: requestId, choice }));
    return true;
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

  /** Pass until a chosen window (the held Pass button); the driver passes this
   *  window and the ones after it. Needs a pending priority decision. */
  const sendPassUntil = useCallback((until: PassUntilKind) => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "pass_until", until }));
  }, []);

  /** Stop holding: drop an armed "Pass until…" without answering anything —
   *  the escape hatch for a hold that survives blocks (docs/board-ui.md "Hold Pass"). */
  const sendStopHolding = useCallback(() => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "pass_until", until: null }));
  }, []);

  /** The loop banner's "Repeat ×N" (docs/game-runtime.md "Decisions in play"):
   *  the driver gives the answers of the round just played N more times, from
   *  the pending question on. Needs a pending decision — the round's next one. */
  const sendRepeat = useCallback((times: number) => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "repeat", times }));
  }, []);

  /** Stop a running repeat, answering nothing: the next question is ours. */
  const sendStopRepeat = useCallback(() => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "repeat", times: 0 }));
  }, []);

  /** Forget every answer this seat told the engine to keep giving (the game
   *  menu's "Forget remembered answers"; docs/board-ui.md). Answers nothing,
   *  so it can be sent between questions. */
  const sendForgetAnswers = useCallback(() => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "forget_answers" }));
  }, []);

  /** Take back the mana tapped at this priority window (XMage's UNDO; docs/game-runtime.md "Undo"). */
  const sendTakeBack = useCallback(() => {
    const s = socketRef.current;
    if (s && s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "take_back" }));
  }, []);

  /** Say something to the table (docs/game-runtime.md "Player chat"): the
   *  server appends it to the stream, so it comes back as a `chat.message`
   *  event like everything else. Seated humans only; the server is the rule —
   *  and when it says no, `chatRefused` carries the line back to the composer. */
  const sendChat = useCallback((text: string) => {
    const s = socketRef.current;
    if (!s || s.readyState !== WebSocket.OPEN) {
      setChatRefused({ message: "Not connected right now — your message wasn't sent.", text });
      return;
    }
    lastChatRef.current = text;
    setChatRefused(null);
    s.send(JSON.stringify({ type: "chat", text }));
  }, []);

  return { events, connection, gone, recovering, sendChat, chatRefused, arrivedSeq, sendDecision, sendError, sendStops, sendUndo, sendPassUntil, sendStopHolding, sendRepeat, sendStopRepeat, sendTakeBack, sendForgetAnswers, mySeat, humanSeats, idleSeatS };
}

// ---- tables (pods) ----
export const tables = {
  /** The tables you sit at, and the open ones you may join without a code. */
  mine: async (): Promise<{ tables: TableView[]; joinable: OpenTable[] }> => get("/api/tables"),
  create: async (name: string, seats: number, visibility?: Visibility): Promise<TableView> => post("/api/tables", { name, seats, ...(visibility ? { visibility } : {}) }),
  get: async (code: string): Promise<TableView> => get(`/api/tables/${q(code)}`),
  join: async (code: string, name: string): Promise<TableView> => post(`/api/tables/${q(code)}/join`, { name }),
  leave: async (code: string): Promise<TableView> => post(`/api/tables/${q(code)}/leave`),
  seat: async (code: string, deck: unknown, name?: string): Promise<TableView> => post(`/api/tables/${q(code)}/seat`, { deck, name }),
  ready: async (code: string, ready: boolean): Promise<TableView> => post(`/api/tables/${q(code)}/ready`, { ready }),
  addAI: async (code: string, cpu: boolean, deck?: unknown): Promise<TableView> => post(`/api/tables/${q(code)}/ai`, { cpu, deck }),
  removeSeat: async (code: string, seat: string): Promise<TableView> => del(`/api/tables/${q(code)}/seats/${seat}`),
  resize: async (code: string, size: number): Promise<TableView> => post(`/api/tables/${q(code)}/size`, { size }),
  start: async (code: string): Promise<TableView & { game_id: string }> => post(`/api/tables/${q(code)}/start`),
  /** Host only: who may watch — public (anyone signed in with the code) or private (players only). */
  setVisibility: async (code: string, visibility: Visibility): Promise<TableView> => post(`/api/tables/${q(code)}/visibility`, { visibility }),
  setRules: async (code: string, rules: TableRules): Promise<TableView> => post(`/api/tables/${q(code)}/rules`, rules),
  /** Watch a started table's game read-only (anyone signed in with the code; a private table refuses). */
  watch: async (code: string): Promise<{ game_id: string }> => post(`/api/tables/${q(code)}/watch`),
  /** Host only: allowlist an email and send it a sign-in link that lands on this table. */
  invite: async (code: string, email: string): Promise<{ invited: string; sent?: string }> => post(`/api/tables/${q(code)}/invite`, { email }),
  /** Host only: the table shows on this person's Play tab, joinable without the code. */
  invitePerson: async (code: string, userId: string): Promise<TableView> => post(`/api/tables/${q(code)}/invite/${q(userId)}`),
  uninvitePerson: async (code: string, userId: string): Promise<TableView> => del(`/api/tables/${q(code)}/invite/${q(userId)}`),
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
      socket = new WebSocket(`${proto}://${location.host}/ws/tables/${q(code)}`);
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

/** People (docs/share-replays.md): following is a bookmark; what you see of
 *  someone's history is their setting plus each game's own visibility. */
export const people = {
  list: async (): Promise<People> => get("/api/people"),
  search: async (text: string): Promise<Person[]> => (await get<{ people: Person[] }>(`/api/people/search?q=${q(text)}`)).people,
  follow: async (userId: string): Promise<void> => {
    await post(`/api/users/${q(userId)}/follow`, {});
  },
  unfollow: async (userId: string): Promise<void> => {
    await del(`/api/users/${q(userId)}/follow`);
  },
  games: async (userId: string, limit = 50): Promise<PersonGames> => get(`/api/users/${q(userId)}/games?limit=${limit}`),
  setHistoryVisibility: async (visibility: Visibility): Promise<Visibility> =>
    (await post<{ history_visibility: Visibility }>("/api/me/history-visibility", { visibility })).history_visibility,
  hideGame: async (gameId: string, hidden: boolean): Promise<void> => {
    await post(`/api/games/${q(gameId)}/hide`, { hidden });
  },
};
