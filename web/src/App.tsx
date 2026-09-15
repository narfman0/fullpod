import { useEffect, useState } from "react";
import { abortGame, createGame, getStatus } from "./api";
import type { Features } from "./types";
import { NewGame, setupToConfig, type GameSetup } from "./NewGame";
import { Deckbuilder } from "./Deckbuilder";
import { GameView } from "./GameView";
import { Lobby } from "./Lobby";

type View =
  | { screen: "lobby" }
  | { screen: "deckbuilder"; deckId: string | null }
  | { screen: "game"; gameId: string; deckId?: string; starting?: boolean };

type Wizard = null | { initial?: Partial<GameSetup> };

export default function App() {
  const [view, setView] = useState<View>({ screen: "lobby" });
  const [error, setError] = useState<string | null>(null);
  const [wizard, setWizard] = useState<Wizard>(null);
  // Server feature switches (FULLPOD_LLM=off hides every LLM control).
  const [features, setFeatures] = useState<Features>({ llm: true });
  useEffect(() => {
    getStatus().then((s) => setFeatures(s.features)).catch(() => {});
  }, []);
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
  };

  // The wizard produces {seat, opponents}; the server resolves decks and
  // generates a bracket deck when that bracket has none yet.
  const startGame = async (setup: GameSetup) => {
    setError(null);
    // Game mode (xmage vs demo) is the server's call (FULLPOD_GAME_MODE),
    // so a dev box without the Java engine can still play the demo game.
    const gameId = await createGame({ ...setupToConfig(setup), ...(playerName.trim() ? { player_name: playerName.trim() } : {}) });
    setWizard(null);
    setView({ screen: "game", gameId, deckId: setup.seat.kind === "deck" ? setup.seat.deck_id : undefined });
  };

  if (view.screen === "game") {
    return (
      <GameView
        gameId={view.gameId}
        deckId={view.deckId}
        onExit={() => {
          void abortGame(view.gameId);
          setView({ screen: "lobby" });
        }}
      />
    );
  }

  if (view.screen === "deckbuilder") {
    return (
      <Deckbuilder
        deckId={view.deckId}
        onClose={() => setView({ screen: "lobby" })}
        onPlay={(deckId) => setWizard({ initial: { seat: { kind: "deck", deck_id: deckId, name: "your deck" } } })}
      />
    );
  }

  return (
    <>
      {error && <div className="toast-error" onClick={() => setError(null)}>{error}</div>}
      <Lobby
        features={features}
        playerName={playerName}
        setPlayerName={savePlayerName}
        onNewGame={(initial) => setWizard({ initial })}
        onEdit={(deckId) => setView({ screen: "deckbuilder", deckId })}
        onNew={() => setView({ screen: "deckbuilder", deckId: null })}
      />
      {wizard && <NewGame features={features} initial={wizard.initial} onStart={startGame} onClose={() => setWizard(null)} />}
    </>
  );
}
