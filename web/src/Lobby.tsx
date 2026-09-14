import { useEffect, useState } from "react";
import { createGame, deleteDeck, listDecks, saveDeck } from "./api";
import type { DeckSummary } from "./types";

const COLORS: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };

export function Lobby({
  onPlay,
  onEdit,
  onNew,
}: {
  onPlay: (deckId: string | null) => void;
  onEdit: (deckId: string) => void;
  onNew: () => void;
}) {
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [paste, setPaste] = useState("");
  const [pasteName, setPasteName] = useState("Pasted deck");

  const refresh = () => listDecks().then(setDecks);
  useEffect(() => {
    refresh();
  }, []);

  const importPaste = async () => {
    const d = await saveDeck({ paste, name: pasteName });
    setPasteOpen(false);
    setPaste("");
    await refresh();
    onEdit(d.deck_id);
  };

  return (
    <main className="lobby">
      <div className="lobby-head">
        <h1>Full Pod</h1>
        <p>Build a deck, then play a rules-enforced game against an AI pilot.</p>
      </div>

      <div className="lobby-actions">
        <button className="primary" onClick={onNew}>+ New deck</button>
        <button onClick={() => setPasteOpen((v) => !v)}>Paste a decklist</button>
        <button className="ghost" onClick={() => onPlay(null)}>Quick game (random precon)</button>
      </div>

      {pasteOpen && (
        <div className="paste-box">
          <input value={pasteName} onChange={(e) => setPasteName(e.target.value)} placeholder="Deck name" />
          <textarea
            value={paste}
            onChange={(e) => setPaste(e.target.value)}
            placeholder={"1 Sol Ring\n1 Command Tower\n…\n\n1 Your Commander"}
            rows={8}
          />
          <button className="primary" disabled={!paste.trim()} onClick={importPaste}>Import</button>
        </div>
      )}

      <h2 className="decks-title">Your decks</h2>
      <div className="deck-grid">
        {decks.map((d) => (
          <div key={d.deck_id} className="deck-card">
            <div className="deck-card-name">{d.name}</div>
            <div className="deck-card-meta">
              {d.commanders[0] ?? "no commander"} · {d.card_count} cards
            </div>
            <div className="deck-card-actions">
              <button className="primary" onClick={() => onPlay(d.deck_id)}>Play</button>
              <button onClick={() => onEdit(d.deck_id)}>Edit</button>
              <button className="x" onClick={async () => { await deleteDeck(d.deck_id); refresh(); }}>Delete</button>
            </div>
          </div>
        ))}
        {decks.length === 0 && <p className="muted">No decks yet — create or paste one to get started.</p>}
      </div>
    </main>
  );
}

// createGame is used by App; re-export to keep imports in one place.
export { createGame };
export { COLORS };
