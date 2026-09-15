import { useState } from "react";
import { abortGame, createGame, opponentConfig } from "./api";
import { Deckbuilder } from "./Deckbuilder";
import { GameView } from "./GameView";
import { Lobby } from "./Lobby";
import type { Opponent } from "./types";

type View =
  | { screen: "lobby" }
  | { screen: "deckbuilder"; deckId: string | null }
  | { screen: "game"; gameId: string; starting?: boolean };

export default function App() {
  const [view, setView] = useState<View>({ screen: "lobby" });
  const [error, setError] = useState<string | null>(null);
  const [opponent, setOpponent] = useState<Opponent>({ type: "precon" });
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

  // Your seat: one of your decks (deck_id), a bundled precon (human_precon_id), or a random precon.
  const startGame = async (deckId: string | null, humanPreconId?: string) => {
    setError(null);
    try {
      // Game mode (xmage vs demo) is the server's call (FULLPOD_GAME_MODE),
      // so a dev box without the Java engine can still play the demo game.
      const seat = deckId ? { deck_id: deckId } : humanPreconId ? { human_precon_id: humanPreconId } : {};
      const gameId = await createGame({ ...seat, ...opponentConfig(opponent), ...(playerName.trim() ? { player_name: playerName.trim() } : {}) });
      setView({ screen: "game", gameId });
    } catch (e) {
      setError(String(e));
    }
  };

  if (view.screen === "game") {
    return (
      <GameView
        gameId={view.gameId}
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
        onPlay={(deckId) => startGame(deckId)}
      />
    );
  }

  return (
    <>
      {error && <div className="toast-error" onClick={() => setError(null)}>{error}</div>}
      <Lobby
        opponent={opponent}
        setOpponent={setOpponent}
        playerName={playerName}
        setPlayerName={savePlayerName}
        onPlay={startGame}
        onPlayPrecon={(preconId) => startGame(null, preconId)}
        onEdit={(deckId) => setView({ screen: "deckbuilder", deckId })}
        onNew={() => setView({ screen: "deckbuilder", deckId: null })}
      />
    </>
  );
}
