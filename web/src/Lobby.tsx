import { useEffect, useMemo, useState } from "react";
import { admin, createGame, deleteHistory, getChangelog, getSpectate, getStatus, getUsage, listAIDecks, listDecks, listGames, listGamesPage, listPrecons, people as peopleApi, reports, saveDeck, setPassword, tables } from "./api";
import { AccountSheet, STATE_BADGE, STATE_WORDS } from "./Account";
import { AdSlot } from "./Plans";
import { BRACKET_TITLE, BRACKETS } from "./brackets";
import type { DeckSource } from "./Deckbuilder";
import { COLORS, Pips } from "./DeckList";
import { People, seatOf } from "./People";
import { ReviewSheet } from "./Review";
import { openReport } from "./report";
import { reason } from "./reason";
import type { GameSetup } from "./NewGame";
import { Glyph, GlyphButton } from "./glyphs";
import { SettingsSheet } from "./Settings";
import { Loading } from "./Loading";
import { ShareButton, shareLink } from "./share";

import type { AIDeckSummary, ChangelogEntry, Deck, DeckSummary, Features, GameSummary, Me, OwnerAlert, Precon, ProblemReport, OpenTable, ServerStatus, Spectate, TableView, UsageSummary } from "./types";

/** Remembers the newest changelog entry a visitor has dismissed, so the "what's
 *  new" pip only shows up after a promotion they haven't seen (docs/changelog.md). */
const CHANGELOG_SEEN_KEY = "fullpod.changelogSeenSha";

const MOXFIELD_DECK_URL = "https://moxfield.com/decks/";
const MOXFIELD_LINK = /^(https?:\/\/)?(www\.)?moxfield\.com\/decks\//i;

/** A paste that is a Moxfield deck link rather than a decklist. Nothing reads
 *  Moxfield (docs/decks.md "The Moxfield link"), and a link parses as one
 *  unknown card, so recognising it is how we say what to paste instead. */
function isMoxfieldLink(text: string): boolean {
  return MOXFIELD_LINK.test(text.trim());
}

/** What to do with the link they pasted. The sentence carries the whole answer,
 *  because there is no button that would do it for them. The server says the
 *  same thing (`routes/decks.LINK_IS_NOT_A_LIST`); this is the copy that keeps
 *  the box open with their text still in it. */
const LINK_IS_NOT_A_LIST =
  "That's a link, not a decklist. Open the deck on Moxfield, Export → .txt, and paste the list itself — then add the link on the deck's own page to keep a way back to it.";

/** The one line the editor opens with after an import: what came in, or that
 *  it wants a look first. An import used to land silently, so a list that
 *  dropped cards looked like a clean one (docs/decks.md "Import, validation,
 *  export"). */
function importFlash(d: Deck): string {
  const n = d.validation?.warnings?.length ?? 0;
  if (n > 0) return `Imported · check ${n} warning${n === 1 ? "" : "s"}`;
  return `Imported · ${d.card_count} cards`;
}

type Tab = "play" | "decks" | "history" | "people" | "spectate";
const TABS: { id: Tab; label: string }[] = [
  { id: "play", label: "Play" },
  { id: "decks", label: "Decks" },
  { id: "history", label: "History" },
  { id: "people", label: "People" },
  { id: "spectate", label: "Spectate" },
];
const TAB_KEY = "fullpod.lobbyTab";

function isTab(v: string | null | undefined): v is Tab {
  return v === "play" || v === "decks" || v === "history" || v === "people" || v === "spectate";
}

/** A tab name from a hash or the saved one. "AI opponents" became a section of
 *  Decks (2026-09-19), so an old `#ai` link and a stale saved `ai` land there. */
function asTab(v: string | null | undefined): Tab | null {
  if (v === "ai") return "decks";
  return isTab(v) ? v : null;
}

/** History's search and filters (docs/board-ui.md "History"): they live in
 *  the hash — `#history?q=…&result=won` — so a filtered view is a link and
 *  Back works, like the tab itself. `all` is the owner's "every game on the
 *  box" view, a chip in the same row. */
type HistoryFilter = { q: string; result: string; format: string; person: string; since: string; until: string; all: boolean };
const NO_FILTER: HistoryFilter = { q: "", result: "", format: "", person: "", since: "", until: "", all: false };
const RESULT_CHIPS: [string, string][] = [["won", "won"], ["lost", "lost"], ["done", "finished"], ["aborted", "left"], ["paused", "paused"], ["live", "live"]];
const PAGE = 40;

/** `#history?q=…` → the tab name and its query. */
function splitHash(hash: string): [string, URLSearchParams] {
  const [name, query = ""] = hash.replace(/^#/, "").split("?", 2);
  return [name, new URLSearchParams(query)];
}

function filterFromQuery(p: URLSearchParams): HistoryFilter {
  return {
    q: p.get("q") ?? "",
    result: p.get("result") ?? "",
    format: p.get("format") ?? "",
    person: p.get("person") ?? "",
    since: p.get("since") ?? "",
    until: p.get("until") ?? "",
    all: p.get("all") === "1",
  };
}

function filterActive(f: HistoryFilter): boolean {
  return !!(f.q || f.result || f.format || f.person || f.since || f.until || f.all);
}

/** The hash for a tab; History carries its filters. */
function hashFor(tab: Tab, f: HistoryFilter): string {
  if (tab !== "history" || !filterActive(f)) return `#${tab}`;
  const p = new URLSearchParams();
  for (const k of ["q", "result", "format", "person", "since", "until"] as const) if (f[k]) p.set(k, f[k]);
  if (f.all) p.set("all", "1");
  return `#history?${p.toString()}`;
}

/** The URL hash wins (back button / reload / shared link), then the last tab used. */
function initialTab(): Tab {
  const fromHash = asTab(splitHash(window.location.hash)[0]);
  if (fromHash) return fromHash;
  try {
    return asTab(localStorage.getItem(TAB_KEY)) ?? "play";
  } catch {
    /* private mode */
    return "play";
  }
}

function initialFilter(): HistoryFilter {
  const [name, query] = splitHash(window.location.hash);
  return name === "history" ? filterFromQuery(query) : NO_FILTER;
}

function when(ts: number | null): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  if (mins < 60 * 24) return `${Math.round(mins / 60)} h ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function Lobby({
  features = { llm: true },
  me = null,
  onAdmin,
  onLogout,
  onTable,
  onReplay,
  onWatch,
  onRejoin,
  onResume,
  playerName,
  setPlayerName,
  onNewGame,
  onEdit,
  onView,
  onNew,
}: {
  features?: Features;
  me?: Me | null;
  onAdmin?: () => void;
  onLogout?: () => void;
  onTable?: (code: string) => void;
  /** Open a replay; `pov` is the seat to watch from (someone else's history opens from their seat);
   *  `at` an event seq to open scrubbed to (a review's "Show me"). */
  onReplay?: (gameId: string, pov?: string, at?: number) => void;
  /** Watch a public game from the Spectate tab — live, or its replay (docs/spectate.md). */
  onWatch?: (gameId: string) => void;
  onRejoin?: (gameId: string) => void;
  /** Continue a paused game (docs/save-resume.md); rejects with the server's reason. */
  onResume?: (gameId: string, opponent?: "llm") => Promise<void>;
  playerName: string;
  setPlayerName: (name: string) => void;
  onNewGame: (initial?: Partial<GameSetup>) => void;
  /** Open one of your decks in the builder (Strengthen and the Moxfield link
   *  live there, with the deck they are about). `flash` is a one-line note the
   *  editor opens with — what an import brought in. */
  onEdit: (deckId: string, flash?: string) => void;
  /** Open a deck that isn't yours in the builder's read-only view (precon, generated deck). */
  onView: (source: DeckSource) => void;
  onNew: () => void;
}) {
  const [tab, setTabState] = useState<Tab>(initialTab);
  // Every fetched list is null until its first response (#85): an empty array
  // is the server's answer, never the default.
  const [decks, setDecks] = useState<DeckSummary[] | null>(null);
  const [aiDecks, setAiDecks] = useState<AIDeckSummary[] | null>(null);
  const [precons, setPrecons] = useState<Precon[] | null>(null);
  // One of the Decks tab's three lists came back an error (an expired session,
  // a restarting server). Without this an empty shelf reads as "no decks yet",
  // which is a claim about the account rather than about the request.
  const [deckLoadFailed, setDeckLoadFailed] = useState(false);
  const [games, setGames] = useState<GameSummary[] | null>(null);
  // Spectate: public games live now and finished recently; the live list
  // is re-read every 10 s while the tab is open.
  const [spectate, setSpectate] = useState<Spectate | null>(null);
  // A game's review, open as a sheet over History (docs/game-review.md).
  const [reviewing, setReviewing] = useState<{ gameId: string; seat: string } | null>(null);
  // History's search and filters, mirrored in the hash; `next` is the cursor
  // of the page after the rows shown, null on the last one.
  const [filter, setFilter] = useState<HistoryFilter>(initialFilter);
  const [qInput, setQInput] = useState(filter.q);
  const [next, setNext] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [status, setStatus] = useState<ServerStatus | null>(null);
  const [changelog, setChangelog] = useState<ChangelogEntry[]>([]);
  const [unseenChangelog, setUnseenChangelog] = useState(false);
  const [showWhatsNew, setShowWhatsNew] = useState(false);
  // Owner-only banner (docs/app-health.md): engine down, pool starved, budget, disk, stuck games.
  const [alerts, setAlerts] = useState<OwnerAlert[]>([]);
  const [showSettings, setShowSettings] = useState(false);
  // `#account` opens the sheet: where the Patreon callback lands, with what
  // happened in the query (docs/patreon.md). The tab sync below then puts the
  // tab's own hash back, so a reload does not reopen it.
  const [showAccount, setShowAccount] = useState(() => splitHash(window.location.hash)[0] === "account");
  const [patreonOutcome] = useState(() => {
    const [name, query] = splitHash(window.location.hash);
    return name === "account" ? new URLSearchParams(query).get("patreon") : null;
  });
  // Your open problem reports, by game: a History row says where the report it
  // carries got to, and the Account sheet stays the list (docs/app-health.md).
  // A closed report is done for ever and leaves that list, so it leaves the row.
  const [myReports, setMyReports] = useState<ProblemReport[]>([]);
  // Who you follow (People tab, and the follow links in History).
  const [following, setFollowing] = useState<Set<string>>(new Set());
  const [resumeError, setResumeError] = useState<string | null>(null);
  const resume = onResume
    ? async (id: string, opponent?: "llm") => {
        setResumeError(null);
        try {
          await onResume(id, opponent);
        } catch (e) {
          setResumeError(`Couldn't resume: ${e instanceof Error ? e.message : String(e)}`);
        }
      }
    : undefined;
  const [myTables, setMyTables] = useState<TableView[]>([]);
  // Open tables of people who know you: joined from here, no code typed.
  const [openTables, setOpenTables] = useState<OpenTable[]>([]);
  const [joinCode, setJoinCode] = useState("");
  const [tableError, setTableError] = useState<string | null>(null);
  const llm = features.llm;
  const [preconFilter, setPreconFilter] = useState("");
  const [pasteOpen, setPasteOpen] = useState(false);
  const [paste, setPaste] = useState("");
  // Blank by default: the server names a nameless import after its commander,
  // so the field is a choice, not a default nobody meant to keep.
  const [pasteName, setPasteName] = useState("");
  const [pasteError, setPasteError] = useState<string | null>(null);

  const setTab = (t: Tab) => {
    setTabState(t);
    try {
      localStorage.setItem(TAB_KEY, t);
    } catch {
      /* ignore */
    }
    const h = hashFor(t, filter);
    if (window.location.hash !== h) window.history.pushState(null, "", h);
  };
  /** Change History's filters; a chip is a history entry (Back undoes it), typing is not. */
  const updateFilter = (patch: Partial<HistoryFilter>, push = true) => {
    const f = { ...filter, ...patch };
    setFilter(f);
    if (patch.q !== undefined) setQInput(patch.q);
    const h = hashFor("history", f);
    if (window.location.hash !== h) (push ? window.history.pushState : window.history.replaceState).call(window.history, null, "", h);
  };
  useEffect(() => {
    const t = window.setTimeout(() => {
      if (qInput !== filter.q) updateFilter({ q: qInput }, false);
    }, 300);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qInput]);
  useEffect(() => {
    // Keep the hash in sync on first paint (a saved tab has no hash yet) and follow the back button.
    const h0 = hashFor(tab, filter);
    if (window.location.hash !== h0) window.history.replaceState(null, "", h0);
    const onPop = () => {
      const [name, query] = splitHash(window.location.hash);
      const h = asTab(name);
      if (!h) return;
      setTabState(h);
      if (h === "history") {
        const f = filterFromQuery(query);
        setFilter(f);
        setQInput(f.q);
      }
      try {
        localStorage.setItem(TAB_KEY, h);
      } catch {
        /* ignore */
      }
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const historyQuery = { limit: PAGE, ...filter, all: filter.all && me?.role === "owner" };
  const filterKey = JSON.stringify(historyQuery);
  /** History's first page for the current filters. */
  const loadHistory = () =>
    listGamesPage(historyQuery)
      .then((r) => {
        setGames(r.games);
        setNext(r.next);
      })
      .catch(() => {});
  const more = async () => {
    if (!next) return;
    setLoadingMore(true);
    try {
      const r = await listGamesPage({ ...historyQuery, cursor: next });
      setGames((gs) => [...(gs ?? []), ...r.games.filter((g) => !(gs ?? []).some((h) => h.game_id === g.game_id))]);
      setNext(r.next);
    } catch {
      /* the button stays; try again */
    } finally {
      setLoadingMore(false);
    }
  };
  const refresh = () =>
    Promise.all([
      // The three lists behind the Decks tab catch as one: a rejection must not
      // abort the rest of the refresh, and must not leave the tab saying there
      // are no decks — the line above the grid says what actually happened.
      Promise.all([listDecks().then(setDecks), listAIDecks().then(setAiDecks), listPrecons().then(setPrecons)])
        .then(() => setDeckLoadFailed(false))
        .catch(() => setDeckLoadFailed(true)),
      tab === "history" ? loadHistory() : listGames(8).then(setGames).catch(() => {}),
      // The box's ledger is the owner's (403 for anyone else); an account's own
      // balance comes with /api/me.
      llm && (me?.role ?? "owner") === "owner" ? getUsage().then(setUsage).catch(() => {}) : Promise.resolve(),
      getStatus().then(setStatus).catch(() => {}),
      tables
        .mine()
        .then((t) => {
          setMyTables(t.tables);
          setOpenTables(t.joinable ?? []);
        })
        .catch(() => {}),
      me ? peopleApi.list().then((p) => setFollowing(new Set(p.following.map((f) => f.user_id)))).catch(() => {}) : Promise.resolve(),
      me ? reports.mine().then(setMyReports).catch(() => {}) : Promise.resolve(),
    ]);
  // The newest open report per game — what a History row shows.
  const reportsByGame = new Map<string, ProblemReport>();
  for (const r of myReports) if (r.game_id && !reportsByGame.has(r.game_id)) reportsByGame.set(r.game_id, r);
  const follow = async (userId: string) => {
    await peopleApi.follow(userId);
    setFollowing((s) => new Set([...s, userId]));
  };
  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [llm, tab === "history", filterKey]);
  // The filter row's choices come from the rows on screen (plus whatever is
  // chosen, so a link's filter stays selectable before its rows load).
  const formats = useMemo(() => {
    const s = new Set<string>();
    for (const g of games ?? []) if (g.format) s.add(g.format);
    if (filter.format) s.add(filter.format);
    return [...s].sort();
  }, [games, filter.format]);
  const peopleAtMyGames = useMemo(() => {
    const m = new Map<string, string>();
    for (const g of games ?? [])
      for (const s of g.seats) {
        const id = g.seat_people?.[s.seat];
        if (id && id !== me?.user_id && !m.has(id)) m.set(id, s.label);
      }
    if (filter.person && !m.has(filter.person)) m.set(filter.person, filter.person);
    return [...m];
  }, [games, filter.person, me?.user_id]);
  useEffect(() => {
    if (tab !== "spectate") return;
    const poll = () => getSpectate().then(setSpectate).catch(() => {});
    poll();
    const t = setInterval(poll, 10000);
    return () => clearInterval(t);
  }, [tab]);
  useEffect(() => {
    if (me?.role !== "owner") return;
    const poll = () => admin.alerts().then(setAlerts).catch(() => {});
    poll();
    const t = setInterval(poll, 30000);
    return () => clearInterval(t);
  }, [me?.role]);
  // While the engine warms (after an idle stop on a hosted box), poll until it's ready.
  useEffect(() => {
    if (!status || status.engine === "ready" || status.engine === "off") return;
    const t = setInterval(() => getStatus().then(setStatus).catch(() => {}), 4000);
    return () => clearInterval(t);
  }, [status]);
  // Release notes: fetched once (it only changes on a redeploy, not the 30s
  // status poll). A brand-new visitor has nothing to "see" yet — mark the
  // newest entry seen silently rather than dumping the whole history on them.
  useEffect(() => {
    getChangelog()
      .then((entries) => {
        setChangelog(entries);
        const newest = entries[0]?.sha;
        if (!newest) return;
        let seen: string | null = null;
        try {
          seen = localStorage.getItem(CHANGELOG_SEEN_KEY);
        } catch {
          /* private mode */
        }
        if (seen === null) {
          try {
            localStorage.setItem(CHANGELOG_SEEN_KEY, newest);
          } catch {
            /* private mode */
          }
          return;
        }
        if (seen !== newest) setUnseenChangelog(true);
      })
      .catch(() => {});
  }, []);
  const dismissChangelog = () => {
    setUnseenChangelog(false);
    setShowWhatsNew(false);
    try {
      if (changelog[0]) localStorage.setItem(CHANGELOG_SEEN_KEY, changelog[0].sha);
    } catch {
      /* private mode */
    }
  };

  const importPaste = async () => {
    const text = paste.trim();
    setPasteError(null);
    try {
      // A link is not a list: nothing here reads Moxfield, so say what to
      // paste instead rather than importing one unknown card (the route
      // refuses it too — this is the version with the box still open and the
      // text still in it).
      if (isMoxfieldLink(text)) {
        setPasteError(LINK_IS_NOT_A_LIST);
        return;
      }
      const d = await saveDeck({ paste, name: pasteName.trim() });
      setPasteOpen(false);
      setPaste("");
      setPasteName("");
      // The deck exists the moment the save returns, so open it now. Anything
      // that fails after this is about the shelf behind us, not about the
      // import: an awaited refresh that rejected used to leave the box open
      // with its error, and a second Import press made a second deck.
      onEdit(d.deck_id, importFlash(d));
      void refresh().catch(() => {});
    } catch (e) {
      setPasteError(reason(e));
    }
  };

  const byBracket = [1, 2, 3, 4, 5].map((b) => [b, (aiDecks ?? []).filter((d) => d.bracket === b)] as const).filter(([, ds]) => ds.length);
  // The heading counts what the section actually shows, not every record the
  // registry returned: a deck outside brackets 1-5 has no group to sit in.
  const curatedCount = byBracket.reduce((n, [, ds]) => n + ds.length, 0);

  return (
    <main className="lobby">
      <div className="lobby-head">
        <h1>Full Pod</h1>
        <p>Build a deck, then play a rules-enforced game against an AI pilot.</p>
      </div>

      <nav className="tabs" role="tablist" aria-label="Lobby">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} className={`tab ${tab === t.id ? "active" : ""}`} onClick={() => setTab(t.id)}>
            {t.label}
            {t.id === "decks" && decks && decks.length > 0 && <span className="tab-count">{decks.length}</span>}
          </button>
        ))}
      </nav>

      {tab === "play" && (
        <section className="tab-panel" role="tabpanel">
          <div className="play-row">
            <label className="name-field">
              <span className="muted">Your name</span>
              <input value={playerName} maxLength={24} placeholder="You" onChange={(e) => setPlayerName(e.target.value)} />
            </label>
            {status && status.engine !== "ready" && status.engine !== "off" && (
              <span className={`engine-pill engine-${status.engine}`}>
                {status.engine === "warming" ? "Warming up the engine…" : "Engine is down"}
              </span>
            )}
            {unseenChangelog && changelog[0] && (
              <button type="button" className="whatsnew-pill" onClick={() => setShowWhatsNew((s) => !s)}>
                What's new
              </button>
            )}
            {llm && me?.credits && (me?.role ?? "owner") !== "owner" && (
              <span
                className={`usage-pill ${me.credits.balance_usd <= 0 ? "over" : me.credits.balance_usd < (me.credits.estimates_usd.game ?? 0) ? "warn" : ""}`}
                title={`Credit you can spend on AI opponents and reviews. Charged this month $${me.credits.month_charged_usd.toFixed(2)}${me.credits.reserved_usd > 0 ? ` · $${me.credits.reserved_usd.toFixed(2)} held by games you have running` : ""}. A game costs about $${(me.credits.estimates_usd.game ?? 0).toFixed(2)}.`}
              >
                ${Math.max(me.credits.balance_usd, 0).toFixed(2)} left
              </span>
            )}
            {llm && usage && (me?.role ?? "owner") === "owner" && (
              <span
                className={`usage-pill ${usage.over_budget ? "over" : usage.budget_warning ? "warn" : ""}`}
                title={`month $${usage.month_usd.toFixed(2)} · all time $${usage.total_usd.toFixed(2)} · ${usage.calls} calls · ${Object.entries(usage.by_kind).map(([k, v]) => `${k} $${v.toFixed(2)}`).join(", ")} · ${Object.entries(usage.by_provider).map(([p, v]) => `${p} $${v.toFixed(2)}`).join(", ")}`}
              >
                today ${usage.today_usd.toFixed(2)}
                {usage.daily_budget_usd !== null ? ` of $${usage.daily_budget_usd.toFixed(2)}` : ""}
              </span>
            )}
          </div>

          {showWhatsNew && changelog[0] && (
            <div className="whatsnew-panel">
              <button type="button" className="link whatsnew-close" onClick={dismissChangelog} aria-label="Dismiss">✕</button>
              <h4>What's new — {changelog[0].date}</h4>
              <p>{changelog[0].summary}</p>
              {changelog[0].fixes.length > 0 && (
                <ul>
                  {changelog[0].fixes.map((f) => (
                    <li key={f}>{f}</li>
                  ))}
                </ul>
              )}
              {changelog[0].changes.length > 0 && (
                <ul>
                  {changelog[0].changes.map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <div className="lobby-actions">
            <button className="primary" onClick={() => onNewGame()}>▶ New game</button>
            <button className="ghost" title="You (random precon) vs the standard AI on a random precon" onClick={() => onNewGame({ seat: { kind: "random" }, opponents: [{ kind: "random", cpu: true }] })}>Quick game</button>
          </div>

          <h2 className="decks-title">Play with friends</h2>
          <div className="lobby-actions pod-actions">
            <button
              onClick={async () => {
                try {
                  const t = await tables.create(playerName, 2);
                  onTable?.(t.code);
                } catch (e) {
                  setTableError(String(e));
                }
              }}
            >
              Host a table
            </button>
            <form
              className="join-form"
              onSubmit={async (e) => {
                e.preventDefault();
                const code = joinCode.trim().toUpperCase();
                if (code.length !== 6) return;
                try {
                  await tables.join(code, playerName);
                  onTable?.(code);
                } catch (err) {
                  setTableError(String(err));
                }
              }}
            >
              <input className="code-input" placeholder="CODE" maxLength={6} value={joinCode} onChange={(e) => setJoinCode(e.target.value.toUpperCase())} />
              <button disabled={joinCode.trim().length !== 6}>Join a table</button>
            </form>
            {tableError && <span className="gen-error" role="alert">{tableError}</span>}
          </div>
          {openTables.length > 0 && (
            <ul className="recent-games">
              {openTables.map((t) => (
                <li key={t.code} className="recent-game">
                  <div className="recent-main">
                    <span className="recent-seats">{t.host_name}'s table {t.invited && <span className="badge badge-live">invited you</span>}</span>
                    <span className="recent-meta muted">{t.seats.join(", ")} · {t.seats.length} of {t.size} seats</span>
                  </div>
                  <div className="recent-actions">
                    <button
                      className="primary"
                      onClick={async () => {
                        try {
                          await tables.join(t.code, playerName);
                          onTable?.(t.code);
                        } catch (err) {
                          setTableError(String(err));
                        }
                      }}
                    >
                      Join
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {myTables.length > 0 && (
            <ul className="recent-games">
              {myTables.map((t) => (
                <li key={t.table_id} className="recent-game status-live">
                  <button type="button" className="row recent-main" onClick={() => onTable?.(t.code)}>
                    <span className="recent-seats">Table {t.code} <span className="badge badge-live">{t.status}</span></span>
                    <span className="recent-meta muted">{t.seats.map((s) => s.name).join(", ")} · {t.seats.length} of {t.size} seats</span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          <h2 className="decks-title">Recent games</h2>
          {games === null && <Loading />}
          {games?.length === 0 && <p className="muted">No games yet — ▶ New game picks your deck and opponents.</p>}
          <GameList games={(games ?? []).slice(0, 8)} onReplay={onReplay} onRejoin={onRejoin} onResume={resume} llm={llm} me={me?.user_id} />
        </section>
      )}

      {tab === "decks" && (
        <section className="tab-panel" role="tabpanel">
          {/* The tab's one primary is Play, on a deck card. Making a deck is a
              section's action, so + New deck and Import sit in the "Your decks"
              heading row rather than in a toolbar above it, where they read as
              the page's headline to a returning player whose task is "play my
              deck". + New deck is the primary only when there is nothing to
              play yet. */}
          <div className="decks-head">
            <h2 className="decks-title">Your decks{decks && decks.length > 0 ? ` · ${decks.length}` : ""}</h2>
            <div className="lobby-actions">
              <button className={decks?.length === 0 ? "primary" : "ghost"} onClick={onNew}>+ New deck</button>
              <button className="ghost" onClick={() => setPasteOpen((v) => !v)}>Import a deck</button>
            </div>
          </div>
          {/* The box opens under the heading its result lands beneath, not above
              it. Its format hint is above the textarea, where it can be read
              before the paste rather than after: the commander-last rule is the
              one rule a plain list breaks silently (`parse_decklist` takes the
              trailing block as the commander, so a list with the commander first
              validates with the wrong one), and the Moxfield link — the import
              most players want — was announced only by the placeholder and a
              line below the box. The name field stays mounted when the paste is
              a link, disabled and saying why: unmounting it moved everything
              below up a row on the keystroke that turned a paste into a URL. */}
          {pasteOpen && (
            <div className="paste-box">
              <input
                aria-label="Deck name"
                value={pasteName}
                onChange={(e) => setPasteName(e.target.value)}
                placeholder="Deck name (your commander's, if left blank)"
              />
              <span className="muted" id="paste-hint">
                One card per line (<code>1 Sol Ring</code>). Put your commander last — after a blank line, or just last: a legendary
                creature at the end of the list is the commander, as on Moxfield, whose export (<em>Export → .txt</em>) is already in
                that shape, printings and all. A deck's own page is where you add a link back to it.
              </span>
              <textarea
                aria-label="Decklist"
                aria-describedby="paste-hint"
                value={paste}
                onChange={(e) => { setPaste(e.target.value); setPasteError(null); }}
                placeholder={"1 Sol Ring\n1 Command Tower\n…\n\n1 Your Commander"}
                rows={8}
              />
              {pasteError && <span className="gen-error" role="alert">{pasteError}</span>}
              <button className="primary" disabled={!paste.trim()} onClick={importPaste}>Import</button>
            </div>
          )}
          {deckLoadFailed && <p className="gen-error" role="status">Couldn't load your decks — reload the page.</p>}
          <div className="deck-grid">
            {decks === null && !deckLoadFailed && <Loading what="Loading your decks…" />}
            {(decks ?? []).map((d) => (
              <div key={d.deck_id} className="deck-card">
                <div className="deck-card-name">
                  {d.name} <Pips colors={d.colors} />
                </div>
                <div className="deck-card-meta">
                  <span className="cmd-star">★</span> {d.commanders[0] ?? "no commander"} · {d.card_count} cards
                  {d.bracket ? <span title={BRACKET_TITLE}> · bracket {d.bracket} ({BRACKETS[d.bracket]})</span> : null}
                  {d.source?.moxfield && (
                    <> · <a href={MOXFIELD_DECK_URL + d.source.moxfield} target="_blank" rel="noreferrer">Moxfield</a></>
                  )}
                </div>
                <div className="deck-card-actions">
                  <button className="primary" onClick={() => onNewGame({ seat: { kind: "deck", deck_id: d.deck_id, name: d.name } })}>Play</button>
                  <GlyphButton glyph="edit" label="Edit" title="Open this deck in the editor" className="framed" onClick={() => onEdit(d.deck_id)} />
                  {/* Strengthen and the Moxfield link are in the editor, with
                      the deck they are about. The link itself is on the meta
                      line above, where it reads as what it is. */}
                </div>
              </div>
            ))}
            {/* At zero decks the two free paths were both invisible: the tab
                badge hides, and nothing said the preconstructed decks below are
                playable as they are and clonable from the view they open in. */}
            {decks?.length === 0 && !deckLoadFailed && (
              <p className="muted">
                No decks yet. Build one with + New deck, or Import a deck to paste a list or a Moxfield link — or skip ahead: every
                preconstructed deck below plays as it comes, and opening one lets you clone it into your decks.
              </p>
            )}
          </div>

          {/* Curated decks come from the registry in the repo (docs/golden-decks.md):
              reviewed golden decks, and the ones drafted while generation was a panel
              here. Nothing is generated from the product any more, and nothing is
              removed from it either: a registry deck is a shared entry, so it comes
              and goes in a commit, never on one tap from a browse list.
              The whole section is gated on having one: a registry with a single deck
              in it used to put a heading and a blurb between the player's decks and
              the preconstructed decks — the one shelf a newcomer can play from at
              once. They are not "opponent" decks either, since a row opens a deck you
              can clone or take your own seat with, and a preconstructed deck is just
              as much an opponent in the wizard. */}
          {byBracket.length > 0 && (
            <>
              <h2 className="decks-title">Curated decks · {curatedCount}</h2>
              <p className="muted opp-current">Reviewed decks by bracket, each with a gameplan its pilot follows. Tap one to read it or clone it — any of them can take your seat or an opponent's.</p>
              <div className="ai-decks">
                {byBracket.map(([b, ds]) => (
                  <div key={b} className="ai-bracket">
                    <div className="zone-label" title={BRACKET_TITLE}>
                      Bracket {b} · {BRACKETS[b]} — {ds.length} deck{ds.length === 1 ? "" : "s"}
                    </div>
                    {ds.map((d) => (
                      <div key={d.deck_id} className="deck-row">
                        <button type="button" className="row deck-row-main" title="Open this deck" onClick={() => onView({ kind: "ai_deck", deck_id: d.deck_id })}>
                          <span className="deck-row-text">
                            <span className="deck-row-name">
                              {d.name} <Pips colors={d.colors} />
                            </span>
                            <span className="deck-row-meta">
                              <span className="cmd-star">★</span> {d.commander}{d.archetype ? ` · ${d.archetype}` : ""}
                              {/* Why this row's number differs from the group it sits in. */}
                              {d.estimate && d.estimate.bracket !== d.bracket ? (
                                <span title={BRACKET_TITLE}> · estimated bracket {d.estimate.bracket} by today's rules</span>
                              ) : null}
                            </span>
                          </span>
                          <span className="deck-row-open" aria-hidden="true"><Glyph name="open" /></span>
                        </button>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </>
          )}

          {/* "Precons" is jargon and the shelf had no sentence at all, so the
              143 rows under it read as a list of set codes. */}
          <h2 className="decks-title">Preconstructed decks{precons ? ` · ${precons.length}` : ""}</h2>
          <p className="muted opp-current">Ready-made decks as sold. Open one to read it, clone it into your decks, or play it as it is.</p>
          <div className="precons">
            <input type="search" aria-label="Filter preconstructed decks" placeholder="Filter decks…" value={preconFilter} onChange={(e) => setPreconFilter(e.target.value)} />
            <div className="precon-list">
              {precons === null && !deckLoadFailed && <Loading />}
              {(precons ?? [])
                .filter((p) => !preconFilter || `${p.name} ${p.commanders.join(" ")} ${p.set} ${p.strategy}`.toLowerCase().includes(preconFilter.toLowerCase()))
                .map((p) => (
                  <div key={p.precon_id} className="deck-row">
                    <button type="button" className="row deck-row-main" title="Open this deck" onClick={() => onView({ kind: "precon", precon_id: p.precon_id })}>
                      <span className="deck-row-text">
                        <span className="deck-row-name">
                          {p.name} <Pips colors={p.colors} />
                        </span>
                        <span className="deck-row-meta"><span className="cmd-star">★</span> {p.commanders.join(" & ")} · {p.set} {p.released.slice(0, 4)}</span>
                        {/* The one line that says what the deck does. It was the
                            row's `title`, which a phone never shows — and it was
                            the tooltip the row needed for "this opens". */}
                        {p.strategy && <span className="deck-row-meta deck-row-strategy">{p.strategy}</span>}
                      </span>
                      <span className="deck-row-open" aria-hidden="true"><Glyph name="open" /></span>
                    </button>
                  </div>
                ))}
            </div>
          </div>
        </section>
      )}

      {tab === "history" && (
        <section className="tab-panel" role="tabpanel">
          <h2 className="decks-title">
            {filter.all ? "Every game on the box" : "Your games"}{games ? ` · ${games.length}${next ? "+" : ""}` : ""}
          </h2>
          <div className="history-filters">
            <input
              type="search"
              className="history-search"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              placeholder="Search decks, players, format, id"
              aria-label="Search your games"
            />
            <div className="chips" role="group" aria-label="Result">
              {RESULT_CHIPS.map(([v, label]) => (
                <button key={v} type="button" className={`chip ${filter.result === v ? "on" : ""}`} aria-pressed={filter.result === v} onClick={() => updateFilter({ result: filter.result === v ? "" : v })}>
                  {label}
                </button>
              ))}
              {me?.role === "owner" && (
                <button type="button" className={`chip ${filter.all ? "on" : ""}`} aria-pressed={filter.all} title="Owner view: every game on the box, not only yours" onClick={() => updateFilter({ all: !filter.all })}>
                  everyone's
                </button>
              )}
            </div>
            <div className="history-selects">
              <select value={filter.format} aria-label="Format" onChange={(e) => updateFilter({ format: e.target.value })}>
                <option value="">Any format</option>
                {formats.map((f) => <option key={f} value={f}>{f}</option>)}
              </select>
              <select value={filter.person} aria-label="Played with" onChange={(e) => updateFilter({ person: e.target.value })}>
                <option value="">With anyone</option>
                {peopleAtMyGames.map(([id, name]) => <option key={id} value={id}>with {name}</option>)}
              </select>
              <label className="muted">from <input type="date" value={filter.since} aria-label="From" onChange={(e) => updateFilter({ since: e.target.value })} /></label>
              <label className="muted">to <input type="date" value={filter.until} aria-label="To" onChange={(e) => updateFilter({ until: e.target.value })} /></label>
              {filterActive(filter) && <button type="button" className="link" onClick={() => updateFilter(NO_FILTER)}>Clear</button>}
            </div>
          </div>
          {games === null && <Loading />}
          {games?.length === 0 && <p className="muted">{filterActive(filter) ? "No game matches." : "Nothing yet."}</p>}
          {resumeError && <p className="gen-error">{resumeError}</p>}
          <GameList
            games={games ?? []}
            reportsByGame={reportsByGame}

            onOpenAccount={() => setShowAccount(true)}
            onReplay={onReplay}
            onRejoin={onRejoin}
            onResume={resume}
            llm={llm}
            onDelete={async (id) => { await deleteHistory(id); await refresh(); }}
            onHide={async (id, hidden) => { await peopleApi.hideGame(id, hidden); await refresh(); }}
            showSpend={llm}
            me={me?.user_id}
            isOwner={me?.role === "owner"}
            following={following}
            onFollow={follow}
            onReview={llm ? (id, seat) => setReviewing({ gameId: id, seat }) : undefined}
          />
          {next && (
            <button type="button" className="history-more" disabled={loadingMore} onClick={() => void more()}>
              {loadingMore ? "Loading…" : "More"}
            </button>
          )}
          {reviewing && (
            <ReviewSheet
              gameId={reviewing.gameId}
              seat={reviewing.seat}
              onClose={() => setReviewing(null)}
              onJump={onReplay ? (seq) => { setReviewing(null); onReplay(reviewing.gameId, reviewing.seat, seq); } : undefined}
            />
          )}
        </section>
      )}

      {tab === "spectate" && (
        <section className="tab-panel" role="tabpanel">
          <h2 className="decks-title">Live now{spectate ? ` · ${spectate.live.length}` : ""}</h2>
          {spectate && spectate.live.length === 0 && <p className="muted">No public game is running right now.</p>}
          {!spectate && <p className="muted">Looking…</p>}
          {spectate && spectate.live.length > 0 && <GameList games={spectate.live} onWatch={onWatch} spectating me={me?.user_id} following={following} onFollow={follow} />}
          <h2 className="decks-title">Recently finished{spectate ? ` · ${spectate.recent.length}` : ""}</h2>
          {spectate && spectate.recent.length === 0 && <p className="muted">Nothing public has finished yet.</p>}
          {spectate && spectate.recent.length > 0 && <GameList games={spectate.recent} onWatch={onWatch} spectating me={me?.user_id} following={following} onFollow={follow} />}
        </section>
      )}

      {tab === "people" && (
        <People
          me={me}
          renderGames={(gs, personId) => <GameList games={gs} onReplay={onReplay} povFor={personId} me={me?.user_id} following={following} onFollow={follow} />}
        />
      )}

      {me && (
        <div className="account-bar">
          <span>Signed in as {me.email || me.name || me.user_id}{me.role === "owner" ? " · owner" : ""}</span>
          <button
            className="link"
            title={me.has_password ? "Change or clear your password" : "Set a password so signing in doesn't need an email"}
            onClick={() => promptPassword(!!me.has_password)}
          >
            {me.has_password ? "Change password" : "Set password"}
          </button>
          <GlyphButton glyph="account" label="Account" title={me?.llm_visible ? "Account: your plan and credit, reports, reviews and access tokens" : "Account: your reports, history, playmats and access tokens"} onClick={() => setShowAccount(true)} />
          <GlyphButton glyph="settings" label="Settings" onClick={() => setShowSettings(true)} />
          <GlyphButton glyph="idea" label="Send an idea" title="Send an idea — or a problem outside a game; same queue as in-game reports" onClick={() => openReport({})} />
          {me.role === "owner" && onAdmin && <button className="link" onClick={onAdmin}>Admin</button>}
          {onLogout && <GlyphButton glyph="signout" label="Sign out" onClick={onLogout} />}
        </div>
      )}
      {showSettings && <SettingsSheet onClose={() => setShowSettings(false)} />}
      {showAccount && <AccountSheet me={me} onClose={() => setShowAccount(false)} onReplay={onReplay} patreonOutcome={patreonOutcome} />}
      {me?.ads && <AdSlot onPlans={() => setShowAccount(true)} />}
      <footer className="lobby-foot muted">
        Card data and images from{" "}
        <a href="https://scryfall.com" target="_blank" rel="noreferrer">Scryfall</a>. Full Pod is unofficial fan content and is not
        affiliated with or endorsed by Wizards of the Coast.
      </footer>
      {features.maintenance && <div className="engine-pill engine-down">Maintenance mode — new games are paused</div>}
      {!!status?.max_games && status.games_running >= status.max_games && (
        <div className="engine-pill engine-warming">Every table is taken right now — a new game has to wait for one to finish</div>
      )}
      {alerts.length > 0 && (
        <button type="button" className="row owner-alerts" onClick={onAdmin} title="Open Admin → Health">
          {alerts.map((a) => (
            <span key={a.key} className={`engine-pill ${a.level === "error" ? "engine-down" : ""}`}>{a.text}</span>
          ))}
        </button>
      )}
    </main>
  );
}

/** Set / change / clear the password via prompts (same style as promptReport).
 *  Forgot it? A magic link still signs in; then set a new one here. */
async function promptPassword(hasPassword: boolean): Promise<void> {
  const current = hasPassword ? window.prompt("Current password (needed to change or clear it):") : null;
  if (hasPassword && current === null) return;
  const next = window.prompt(
    hasPassword
      ? "New password (8+ characters; leave empty to remove the password):"
      : "New password (8+ characters). You can then sign in without the email link:",
  );
  if (next === null) return;
  try {
    await setPassword(next, current ?? undefined);
    window.alert(next ? "Password set. The email link keeps working too (it's also the reset path)." : "Password removed — sign-in is back to email links only.");
  } catch (e) {
    window.alert(`Couldn't update the password: ${String(e)}`);
  }
}

// createGame is used by App; re-export to keep imports in one place.
export { createGame };
export { COLORS };

/** "Resume · turn 7" when the last park said which board waits (`game.parked.saved`,
 *  docs/save-resume.md "Snapshots") and the file is still there; plain "Resume" otherwise. */
export function resumeLabel(g: Pick<GameSummary, "snapshot" | "saved">): string {
  const turn = g.snapshot ? g.saved?.turn : null;
  return turn ? `Resume · turn ${turn}` : "Resume";
}

function fmtDuration(s: number | null | undefined): string {
  if (!s) return "";
  return s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

function GameList({ games, onReplay, onWatch, spectating, onRejoin, onResume, llm, onDelete, onHide, showSpend, me, isOwner, following, onFollow, povFor, onReview, reportsByGame, onOpenAccount }: {
  games: GameSummary[];
  /** Your open reports by game (docs/app-health.md): the row says where one got to. */
  reportsByGame?: Map<string, ProblemReport>;
  /** Open the Account sheet, which is the list of your reports and what was done. */
  onOpenAccount?: () => void;
  onReplay?: (id: string, pov?: string, at?: number) => void;
  /** Your own finished games: open the after-action report for your seat (docs/game-review.md). */
  onReview?: (id: string, seat: string) => void;
  /** Spectate rows: someone else's game — the host is named, not "you"; a result is whose, not won/lost; the action is Watch. */
  onWatch?: (id: string) => void;
  spectating?: boolean;
  onRejoin?: (id: string) => void;
  onResume?: (id: string, opponent?: "llm") => Promise<void>;
  /** An LLM provider is configured: a paused game against XMage's AI can also resume with an AI pilot in that seat. */
  llm?: boolean;
  onDelete?: (id: string) => Promise<void>;
  /** Hide a game from (or return it to) your public history (docs/share-replays.md). */
  onHide?: (id: string, hidden: boolean) => Promise<void>;
  showSpend?: boolean;
  /** Your user id: the people at other seats get a follow link. */
  me?: string;
  /** You are the box's owner: you may delete anyone's game (docs/api.md). */
  isOwner?: boolean;
  following?: Set<string>;
  onFollow?: (userId: string) => Promise<void>;
  /** Someone else's history: replays open from this person's seat. */
  povFor?: string;
}) {
  return (
    <ul className="recent-games">
      {games.map((g) => {
        const you = g.seats.find((s) => s.seat === "You");
        const others = g.seats.filter((s) => s.seat !== "You");
        const pov = povFor ? seatOf(g, povFor) : undefined;
        // Every game is running, paused (resumable or read-only), or ended.
        const paused = !g.live && !g.finished;
        const reported = reportsByGame?.get(g.game_id);
        // Whose game it is (a record from before owners were stamped is the
        // owner's): only its creator spends credit on a pilot in the CPU's seat,
        // and only the creator or the owner deletes it — a guest hides it.
        const created = !!me && (g.owner ?? "owner") === me;
        const status = g.live ? "live" : g.aborted ? "aborted" : g.finished ? (spectating ? "done" : g.winner && you && g.winner === you.label ? "won" : g.winner ? "lost" : "done") : g.resume?.resumable ? "paused" : "readonly";
        return (
          <li key={g.game_id} className={`recent-game status-${status}`} title={g.resume?.why ?? g.result ?? ""}>
            <div className="recent-main">
              <div className="recent-seats">
                <span className="recent-you">{spectating ? `${you?.label && you.label !== "You" ? you.label : "Host"}${you?.deck ? ` (${you.deck})` : ""}` : you?.deck ?? you?.label ?? "You"}</span>
                <span className="muted"> vs </span>
                {others.map((o, i) => {
                  const who = g.seat_people?.[o.seat] ?? null;
                  const canFollow = !!who && !!me && who !== me && onFollow && !following?.has(who);
                  return (
                    <span key={o.seat}>
                      {i > 0 && <span className="muted">, </span>}
                      {o.label}
                      {canFollow && <button className="link follow-link" title="Follow: keep their games a tap away on the People tab" onClick={() => void onFollow(who)}>follow</button>}
                    </span>
                  );
                })}
              </div>
              <div className="recent-meta muted">
                {status === "live" && <span className="badge badge-live">live</span>}
                {g.visibility === "private" && <span className="badge" title="Only the people at this game and the owner can see it">private</span>}
                {g.hidden && <span className="badge" title="Left out of your public history; people you play with can still open it if the game is public">hidden</span>}
                {status === "won" && <span className="badge badge-won">won</span>}
                {status === "lost" && <span className="badge badge-lost">lost</span>}
                {status === "aborted" && <span className="badge">left</span>}
                {spectating && status === "done" && g.winner && <span className="badge">{g.winner} won</span>}
                {status === "paused" && <span className="badge badge-paused">paused</span>}
                {status === "readonly" && <span className="badge badge-readonly" title={g.resume?.why}>read-only</span>}
                {g.turns > 0 ? ` ${g.turns} turn${g.turns === 1 ? "" : "s"} · ` : " "}
                {when(g.ended ?? g.started)}
                {g.duration ? ` · ${fmtDuration(g.duration)}` : ""}
                {showSpend && g.usd ? ` · $${g.usd.toFixed(2)}` : ""}
                {g.format ? ` · ${g.format}` : ""}
                {reported && (
                  <>
                    {" · "}
                    <button
                      className={`link badge report-${reported.state}`}
                      title={`You reported this game: ${STATE_WORDS[reported.state] ?? reported.state}${reported.latest_note ? ` — ${reported.latest_note.text}` : ""}. Your account has the whole list.`}
                      onClick={() => onOpenAccount?.()}
                    >
                      {STATE_BADGE[reported.state] ?? "reported"}
                    </button>
                  </>
                )}
              </div>
              {paused && g.resume && <div className="recent-why muted">{g.resume.why}</div>}
            </div>
            <div className="recent-actions">
              {onWatch && <button className={g.live ? "primary" : "link"} title={g.live ? "Watch it live — scrub back any time" : "Watch the replay"} onClick={() => onWatch(g.game_id)}>Watch</button>}
              {onRejoin && g.live && <button className="primary" onClick={() => onRejoin(g.game_id)}>Rejoin</button>}
              {onResume && paused && g.resume?.resumable && (
                <button className="primary" title={g.resume.why} onClick={() => void onResume(g.game_id)}>
                  {resumeLabel(g)}
                </button>
              )}
              {onResume && paused && g.resume?.resumable && llm && created && (g.cpu_seats?.length ?? 0) > 0 && (
                <button className="link" title="Continue from the saved board with an AI pilot in the CPU's seat (docs/save-resume.md)" onClick={() => void onResume(g.game_id, "llm")}>Resume vs AI pilot</button>
              )}
              {onReplay && !g.live && g.turns > 0 && <button className="link" onClick={() => onReplay(g.game_id, pov)}>Replay</button>}
              {onReview && g.finished && !g.aborted && g.turns > 0 && (you || me) && (
                <button className="link" title="What could you have done better? An AI coach reads the game and says (a few cents)" onClick={() => onReview(g.game_id, (me && seatOf(g, me)) || you?.seat || "You")}>Review</button>
              )}
              {g.turns > 0 && g.visibility !== "private" && (
                <ShareButton url={shareLink(g.game_id)} title="Copy a link that opens this replay for anyone, no account needed" />
              )}
              {onHide && !g.live && g.hidden !== undefined && (
                <GlyphButton
                  glyph={g.hidden ? "unhide" : "hide"}
                  label={g.hidden ? "Unhide" : "Hide"}
                  title={g.hidden ? "Unhide: show this game in your public history again" : "Hide: leave this game out of your public history"}
                  onClick={() => void onHide(g.game_id, !g.hidden)}
                />
              )}
              <GlyphButton glyph="report" label="Report" title="Report: something went wrong in this game? Attach its trace to a note for the host." onClick={() => openReport({ gameId: g.game_id, seat: you?.seat })} />
              {onDelete && !g.live && (created || isOwner) && <button className="x" title="Delete this game's logs" onClick={() => onDelete(g.game_id)}>×</button>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
