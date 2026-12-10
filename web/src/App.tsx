import { useEffect, useState } from "react";
import { concedeGame, createGame, getMe, getStatus, logout, pauseGame, renameMe, resumeGame } from "./api";
import { Admin } from "./Admin";
import { Login } from "./Login";
import { PodTable } from "./PodTable";
import { Replay } from "./Replay";
import { ReportHost } from "./report";
import type { Features, Me } from "./types";
import { NewGame, setupToConfig, type GameSetup } from "./NewGame";
import { Deckbuilder, type DeckSource } from "./Deckbuilder";
import { GameView } from "./GameView";
import { Lobby } from "./Lobby";

type View =
  | { screen: "lobby" }
  | { screen: "admin" }
  | { screen: "table"; code: string }
  | { screen: "replay"; gameId: string; at?: number; pov?: string }
  | { screen: "spectate"; gameId: string }
  | { screen: "share"; gameId: string }
  | { screen: "deckbuilder"; source: DeckSource; flash?: string }
  | { screen: "game"; gameId: string; deckId?: string; starting?: boolean };

type Wizard = null | { initial?: Partial<GameSetup> };

/** The setup this tab started `gameId` with, if it did (`startGame`). */
function startedWith(gameId: string): GameSetup | null {
  try {
    const v = JSON.parse(sessionStorage.getItem("fullpod.setup") ?? "null");
    return v && v.gameId === gameId ? (v.setup as GameSetup) : null;
  } catch {
    return null;
  }
}

export default function App() {
  const [view, setViewState] = useState<View>({ screen: "lobby" });
  // The open game is in the URL (`#game/<id>`, so the address bar is a
  // link to it and reload / a new tab land on the board) and, per tab, in
  // sessionStorage for the deck it was opened with — a phone that reloads
  // a backgrounded tab (Safari does) keeps its deck art either way.
  const setView = (v: View) => {
    setViewState(v);
    try {
      if (v.screen === "game") {
        sessionStorage.setItem("fullpod.game", JSON.stringify({ gameId: v.gameId, deckId: v.deckId }));
        if (window.location.hash !== `#game/${v.gameId}`) window.history.pushState(null, "", `#game/${v.gameId}`);
      } else sessionStorage.removeItem("fullpod.game");
    } catch {
      /* ignore */
    }
  };
  const [error, setError] = useState<string | null>(null);
  const [wizard, setWizard] = useState<Wizard>(null);
  // Server feature switches (no Anthropic key → every LLM control hidden) + owner flags.
  const [features, setFeatures] = useState<Features>({ llm: true });
  // Account: null while loading, false when auth is on and we're signed out.
  const [me, setMe] = useState<Me | null | false>(null);
  useEffect(() => {
    getStatus().then((s) => setFeatures(s.features)).catch(() => {});
    getMe()
      .then((m) => setMe(m ?? false))
      .catch(() => setMe(false));
    if (window.location.hash.startsWith("#admin")) setView({ screen: "admin" });
    // The deck a game was opened with, when this tab opened it (the hash
    // carries only the game id).
    const savedDeck = (gameId: string): string | undefined => {
      try {
        const saved = sessionStorage.getItem("fullpod.game");
        if (saved) {
          const v = JSON.parse(saved);
          if (v.gameId === gameId) return v.deckId ?? undefined;
        }
      } catch {
        /* ignore */
      }
      return undefined;
    };
    if (!window.location.hash.startsWith("#game/")) {
      // A tab that lost its hash (an older bookmark, a tab restored to "/")
      // still lands on the game it had open — if the server still has it.
      try {
        const saved = sessionStorage.getItem("fullpod.game");
        if (saved) {
          const { gameId, deckId } = JSON.parse(saved);
          fetch(`/api/games/${gameId}/events`).then((r) => {
            if (r.ok) setView({ screen: "game", gameId, deckId });
            else sessionStorage.removeItem("fullpod.game");
          }).catch(() => {});
        }
      } catch {
        /* ignore */
      }
    }
    const openFromHash = () => {
      // #game/<game_id> — the board itself: your seat if you have one,
      // spectating otherwise (GameView decides from the stream).
      const g = window.location.hash.match(/^#game\/([0-9a-f]{12})$/);
      if (g) setView({ screen: "game", gameId: g[1], deckId: savedDeck(g[1]) });
      const t = window.location.hash.match(/^#t\/([A-Za-z0-9]{6})/);
      if (t) setView({ screen: "table", code: t[1].toUpperCase() });
      // #replay/<game_id>?at=<event seq>&pov=<seat> — a report's "open the
      // game at this step" link (docs/app-health.md).
      const r = window.location.hash.match(/^#replay\/([0-9a-f]{12})(?:\?(.*))?$/);
      if (r) {
        const q = new URLSearchParams(r[2] ?? "");
        const at = q.get("at");
        setView({ screen: "replay", gameId: r[1], at: at !== null && /^\d+$/.test(at) ? Number(at) : undefined, pov: q.get("pov") ?? undefined });
      }
      // #spectate/<game_id> — a public game from the Spectate tab, live or
      // over; the same viewer, back to the tab (docs/spectate.md).
      const sp = window.location.hash.match(/^#spectate\/([0-9a-f]{12})$/);
      if (sp) setView({ screen: "spectate", gameId: sp[1] });
      // #share/<game_id> — a public game's replay, no account needed
      // (docs/share-replays.md "Share links"); handled before the sign-in gate below.
      const sh = window.location.hash.match(/^#share\/([0-9a-f]{12})$/);
      if (sh) setView({ screen: "share", gameId: sh[1] });
    };
    openFromHash();
    window.addEventListener("hashchange", openFromHash);
    return () => window.removeEventListener("hashchange", openFromHash);
  }, []);
  // What this account may use, from /api/me (the public status says `llm`
  // false while the features are held to the owner and testers).
  // llmLocked = shown but not usable (no credit) → the option is grayed out;
  // not `llm_visible` → no LLM control anywhere, not even locked.
  const effective: Features = {
    ...features,
    llm: !!me && me.llm_allowed,
    llmLocked: !!me && me.llm_visible && !me.llm_allowed,
  };
  // With accounts on, the display name lives on the account, not the browser.
  useEffect(() => {
    if (me && me.name) setPlayerName(me.name);
  }, [me]);
  const [playerName, setPlayerName] = useState<string>(() => {
    try {
      return localStorage.getItem("fullpod.playerName") ?? "";
    } catch {
      return "";
    }
  });
  const savePlayerName = (name: string) => {
    setPlayerName(name);
    try {
      localStorage.setItem("fullpod.playerName", name);
    } catch {
      /* per-viewer convenience only */
    }
    if (me) void renameMe(name).catch(() => {});
  };

  // The wizard produces {seat, opponents}; the server resolves decks and
  // generates a bracket deck when that bracket has none yet.
  const startGame = async (setup: GameSetup) => {
    setError(null);
    const gameId = await createGame({ ...setupToConfig(setup), ...(playerName.trim() ? { player_name: playerName.trim() } : {}) });
    // The exact choices, for the game-over popup's Play again: the record
    // names a registry deck but not a precon picked by name (docs/board-ui.md
    // "Game over"). Per tab, like the deck the board was opened with.
    try {
      sessionStorage.setItem("fullpod.setup", JSON.stringify({ gameId, setup }));
    } catch {
      /* the record's own reading is the fallback */
    }
    setWizard(null);
    setView({ screen: "game", gameId, deckId: setup.seat.kind === "deck" ? setup.seat.deck_id : undefined });
  };

  if (view.screen === "share") {
    // No account needed to open this: don't wait on getMe(), don't show Login.
    return <Replay gameId={view.gameId} share onClose={() => { window.location.hash = ""; setView({ screen: "lobby" }); }} />;
  }

  if (me === null) return <main className="lobby"><p className="muted">Loading…</p></main>;

  if (me === false) {
    const err = new URLSearchParams(window.location.hash.replace(/^#login\??/, "")).get("error");
    return <Login error={err} />;
  }

  if (view.screen === "replay") {
    return <Replay gameId={view.gameId} at={view.at} pov={view.pov} onClose={() => { window.location.hash = "#history"; setView({ screen: "lobby" }); }} />;
  }

  if (view.screen === "spectate") {
    return <Replay gameId={view.gameId} closeLabel="← Spectate" onClose={() => { window.location.hash = "#spectate"; setView({ screen: "lobby" }); }} />;
  }

  if (view.screen === "table") {
    return (
      <PodTable
        code={view.code}
        features={effective}
        playerName={playerName}
        onPlay={(gameId, deckId) => setView({ screen: "game", gameId, deckId })}
        onClose={() => { window.location.hash = "#play"; setView({ screen: "lobby" }); }}
      />
    );
  }

  if (view.screen === "admin") {
    return <Admin onClose={() => { window.location.hash = "#play"; setView({ screen: "lobby" }); }} onReplay={(gameId) => setView({ screen: "replay", gameId })} />;
  }

  if (view.screen === "game") {
    return (
      <>
        <GameView
          gameId={view.gameId}
          deckId={view.deckId}
          onPause={async () => {
            await pauseGame(view.gameId);
            window.location.hash = "#history";
            setView({ screen: "lobby" });
          }}
          onConcede={async () => {
            await concedeGame(view.gameId);
          }}
          onNewGame={(initial) => {
            // The wizard only renders on the lobby screen.
            setWizard({ initial });
            window.location.hash = "#play";
            setView({ screen: "lobby" });
          }}
          onReplay={(pov, at) => setView({ screen: "replay", gameId: view.gameId, pov, at })}
          canReview={!!effective.llm}
          reviewCostUsd={me ? (me.credits?.estimates_usd.review ?? undefined) : undefined}
          setup={startedWith(view.gameId)}
          onExit={() => {
            // Leave keeps the seat: the game runs on (a table passes for you
            // after the grace; a solo game waits) and History offers Rejoin.
            window.location.hash = "#history";
            setView({ screen: "lobby" });
          }}
        />
        <ReportHost />
      </>
    );
  }

  if (view.screen === "deckbuilder") {
    // Keyed by what is open: cloning a precon reopens the screen as the copy,
    // and a fresh mount is what loads the new deck.
    const src = view.source;
    return (
      <Deckbuilder
        key={src.kind === "precon" ? `precon:${src.precon_id}` : `${src.kind}:${src.deck_id ?? "new"}`}
        source={src}
        flash={view.flash}
        onClose={() => setView({ screen: "lobby" })}
        onPlay={(seat) => {
          // The wizard only renders on the lobby screen, so leave the deckbuilder too.
          setWizard({ initial: { seat } });
          setView({ screen: "lobby" });
        }}
        onClone={(deckId) => setView({ screen: "deckbuilder", source: { kind: "deck", deck_id: deckId } })}
        llm={!!me && me.llm_visible}
      />
    );
  }

  return (
    <>
      {error && <div className="toast-error" onClick={() => setError(null)}>{error}</div>}
      <Lobby
        features={effective}
        me={me || null}
        onAdmin={() => { window.location.hash = "#admin"; setView({ screen: "admin" }); }}
        onTable={(code) => { window.location.hash = `#t/${code}`; setView({ screen: "table", code }); }}
        onReplay={(gameId, pov, at) => setView({ screen: "replay", gameId, pov, at })}
        onWatch={(gameId) => { window.location.hash = `#spectate/${gameId}`; setView({ screen: "spectate", gameId }); }}
        onRejoin={(gameId) => setView({ screen: "game", gameId })}
        onResume={async (gameId, opponent) => {
          await resumeGame(gameId, opponent);
          setView({ screen: "game", gameId });
        }}
        onLogout={async () => { await logout(); setMe(false); }}
        playerName={playerName}
        setPlayerName={savePlayerName}
        onNewGame={(initial) => setWizard({ initial })}
        onEdit={(deckId, flash) => setView({ screen: "deckbuilder", source: { kind: "deck", deck_id: deckId }, flash })}
        onView={(source) => setView({ screen: "deckbuilder", source })}
        onNew={() => setView({ screen: "deckbuilder", source: { kind: "deck", deck_id: null } })}
      />
      {wizard && (
        <NewGame
          features={effective}
          initial={wizard.initial}
          costUsd={me ? (me.credits?.estimates_usd.game ?? undefined) : undefined}
          onStart={startGame}
          onClose={() => setWizard(null)}
        />
      )}
      <ReportHost />
    </>
  );
}
