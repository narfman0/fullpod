import { useEffect, useRef } from "react";
import type { GameOver } from "./outcome";

/** One way on from a finished game; absent = not offered here. */
export interface GameOverActions {
  onPlayAgain?: () => void;
  onViewBoard?: () => void;
  onReplay?: () => void;
  onReview?: () => void;
  /** What a review costs the account, said on the button (docs/credits.md). */
  reviewCostUsd?: number;
  onLobby: () => void;
}

/**
 * The end of a game, centred over the table (docs/board-ui.md "Game over"):
 * who won from the viewer's seat, and the ways on. ×, Escape and a tap on
 * the backdrop close it; the strip under the table can open it again.
 */
export function GameOverModal({ over, sub, actions, onClose }: { over: GameOver; sub?: string; actions: GameOverActions; onClose: () => void }) {
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    first.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  const { onPlayAgain, onViewBoard, onReplay, onReview, reviewCostUsd, onLobby } = actions;
  // The first offered action is the primary one, and has the focus.
  const primary = onPlayAgain ? "again" : onReplay ? "replay" : "lobby";
  const ref = (k: string) => (k === primary ? first : undefined);
  const cls = (k: string) => (k === primary ? "primary" : "");
  return (
    <div className="game-over-backdrop" onClick={onClose}>
      <div
        className={`game-over${over.youWon ? " won" : ""}${over.aborted ? " aborted" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="game-over-title"
        onClick={(e) => e.stopPropagation()}
      >
        <button className="x game-over-x" title="Close — the board stays up" aria-label="Close" onClick={onClose}>
          ×
        </button>
        <div className="game-over-kicker">{over.aborted ? "Game ended" : "Game over"}</div>
        <h2 id="game-over-title" className="game-over-title">
          {over.headline}
        </h2>
        {sub && <p className="game-over-sub muted">{sub}</p>}
        <div className="game-over-actions">
          {onPlayAgain && (
            <button ref={ref("again")} className={cls("again")} title="A new game with the same seats — the wizard opens to change them" onClick={onPlayAgain}>
              Play again
            </button>
          )}
          {onViewBoard && (
            <button title="Close this and read the final board" onClick={onViewBoard}>
              View board
            </button>
          )}
          {onReplay && (
            <button ref={ref("replay")} className={cls("replay")} title="Step through the game from the start" onClick={onReplay}>
              Replay
            </button>
          )}
          {onReview && (
            <button title="What could you have done better? An AI coach reads the game and says (a few cents)" onClick={onReview}>
              Review{reviewCostUsd !== undefined ? ` · ~$${reviewCostUsd.toFixed(2)}` : ""}
            </button>
          )}
          <button ref={ref("lobby")} className={`${cls("lobby")} game-over-lobby`} onClick={onLobby}>
            ← Lobby
          </button>
        </div>
      </div>
    </div>
  );
}
