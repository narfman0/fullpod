import { useEffect, useState } from "react";
import { createGame, deleteAIDeck, deleteDeck, generateAIDeck, listAIDecks, listDecks, listPrecons, saveDeck } from "./api";
import type { AIDeckSummary, DeckSummary, Opponent, Precon } from "./types";

const COLORS: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };
const BRACKETS: Record<number, string> = { 1: "Exhibition", 2: "Core", 3: "Upgraded", 4: "Optimized", 5: "cEDH" };

function opponentLabel(o: Opponent): string {
  if (o.type === "precon") return "a random precon";
  if (o.type === "precon_deck") return `the precon ${o.name}`;
  if (o.type === "bracket") return `a bracket ${o.bracket} deck`;
  return o.name;
}

export function Lobby({
  opponent,
  setOpponent,
  playerName,
  setPlayerName,
  onPlay,
  onPlayPrecon,
  onEdit,
  onNew,
}: {
  opponent: Opponent;
  setOpponent: (o: Opponent) => void;
  playerName: string;
  setPlayerName: (name: string) => void;
  onPlay: (deckId: string | null) => void;
  onPlayPrecon: (preconId: string) => void;
  onEdit: (deckId: string) => void;
  onNew: () => void;
}) {
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [aiDecks, setAiDecks] = useState<AIDeckSummary[]>([]);
  const [precons, setPrecons] = useState<Precon[]>([]);
  const [preconFilter, setPreconFilter] = useState("");
  const [preconsOpen, setPreconsOpen] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [paste, setPaste] = useState("");
  const [pasteName, setPasteName] = useState("Pasted deck");
  const [genBracket, setGenBracket] = useState(2);
  const [genCommander, setGenCommander] = useState("");
  const [generating, setGenerating] = useState(false);
  const [genError, setGenError] = useState<string | null>(null);

  const refresh = () => Promise.all([listDecks().then(setDecks), listAIDecks().then(setAiDecks), listPrecons().then(setPrecons)]);
  useEffect(() => {
    void refresh();
  }, []);

  const importPaste = async () => {
    const d = await saveDeck({ paste, name: pasteName });
    setPasteOpen(false);
    setPaste("");
    await refresh();
    onEdit(d.deck_id);
  };

  const generate = async () => {
    setGenerating(true);
    setGenError(null);
    try {
      const d = await generateAIDeck(genBracket, genCommander.trim() || undefined);
      await refresh();
      setOpponent({ type: "ai_deck", deck_id: d.deck_id, name: d.name });
    } catch (e) {
      setGenError(String(e));
    } finally {
      setGenerating(false);
    }
  };

  const byBracket = [1, 2, 3, 4, 5].map((b) => [b, aiDecks.filter((d) => d.bracket === b)] as const).filter(([, ds]) => ds.length);

  return (
    <main className="lobby">
      <div className="lobby-head">
        <h1>Full Pod</h1>
        <p>Build a deck, then play a rules-enforced game against an AI pilot.</p>
        <label className="name-field">
          <span className="muted">Your name</span>
          <input value={playerName} maxLength={24} placeholder="You" onChange={(e) => setPlayerName(e.target.value)} />
        </label>
      </div>

      <div className="lobby-actions">
        <button className="primary" onClick={onNew}>+ New deck</button>
        <button onClick={() => setPasteOpen((v) => !v)}>Paste a decklist</button>
        <button className="ghost" onClick={() => onPlay(null)}>Quick game (random precon for you)</button>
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

      <h2 className="decks-title">Opponent</h2>
      <p className="muted opp-current">Play buttons start a game against <b>{opponentLabel(opponent)}</b>.</p>
      <div className="opp-picker">
        <button className={opponent.type === "precon" ? "on" : ""} onClick={() => setOpponent({ type: "precon" })}>Random precon</button>
        {[1, 2, 3, 4, 5].map((b) => (
          <button
            key={b}
            className={opponent.type === "bracket" && opponent.bracket === b ? "on" : ""}
            title={`${BRACKETS[b]} — a random generated deck at this bracket (generated on first use)`}
            onClick={() => setOpponent({ type: "bracket", bracket: b })}
          >
            Bracket {b}
          </button>
        ))}
      </div>

      <div className="gen-box">
        <span className="muted">Generate a new AI deck:</span>
        <select value={genBracket} onChange={(e) => setGenBracket(Number(e.target.value))} disabled={generating}>
          {[1, 2, 3, 4, 5].map((b) => (
            <option key={b} value={b}>Bracket {b} · {BRACKETS[b]}</option>
          ))}
        </select>
        <input
          placeholder="Commander (optional — random if blank)"
          value={genCommander}
          onChange={(e) => setGenCommander(e.target.value)}
          disabled={generating}
        />
        <button className="primary" disabled={generating} onClick={generate}>
          {generating ? "Generating… (1–2 min)" : "Generate"}
        </button>
        {generating && <span className="spinner spinner-sm" />}
        {genError && <span className="gen-error">{genError}</span>}
      </div>

      {byBracket.length > 0 && (
        <div className="ai-decks">
          {byBracket.map(([b, ds]) => (
            <div key={b} className="ai-bracket">
              <div className="zone-label">Bracket {b} · {BRACKETS[b]} · {ds.length}</div>
              {ds.map((d) => {
                const selected = opponent.type === "ai_deck" && opponent.deck_id === d.deck_id;
                return (
                  <div key={d.deck_id} className={`ai-deck ${selected ? "on" : ""}`}>
                    <div className="ai-deck-main" onClick={() => setOpponent({ type: "ai_deck", deck_id: d.deck_id, name: d.name })}>
                      <div className="ai-deck-name">
                        {d.name}
                        <span className="pips">
                          {[...d.colors].map((c) => (
                            <span key={c} className="pip pip-sm" style={{ background: COLORS[c] ?? "#ccc" }} />
                          ))}
                        </span>
                      </div>
                      <div className="ai-deck-meta">
                        ★ {d.commander}{d.archetype ? ` · ${d.archetype}` : ""}
                        {d.estimate && d.estimate.bracket !== d.bracket ? ` · est. bracket ${d.estimate.bracket}` : ""}
                      </div>
                    </div>
                    <button className="x" title="Delete this AI deck" onClick={async () => { await deleteAIDeck(d.deck_id); if (selected) setOpponent({ type: "precon" }); await refresh(); }}>×</button>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      )}

      <h2 className="decks-title">
        Precons · {precons.length}{" "}
        <button className="link" onClick={() => setPreconsOpen((v) => !v)}>{preconsOpen ? "hide" : "show"}</button>
      </h2>
      {preconsOpen && (
        <div className="precons">
          <input placeholder="Filter precons…" value={preconFilter} onChange={(e) => setPreconFilter(e.target.value)} />
          <div className="precon-list">
            {precons
              .filter((p) => !preconFilter || `${p.name} ${p.commander ?? ""} ${p.strategy}`.toLowerCase().includes(preconFilter.toLowerCase()))
              .map((p) => {
                const selected = opponent.type === "precon_deck" && opponent.precon_id === p.precon_id;
                return (
                  <div key={p.precon_id} className={`precon ${selected ? "on" : ""}`}>
                    <div className="ai-deck-main" title={p.strategy}>
                      <div className="ai-deck-name">
                        {p.name}
                        <span className="pips">
                          {[...p.colors].map((c) => (
                            <span key={c} className="pip pip-sm" style={{ background: COLORS[c] ?? "#ccc" }} />
                          ))}
                        </span>
                      </div>
                      <div className="ai-deck-meta">{p.commander ? `★ ${p.commander}` : "no commander line"} · {p.card_count} cards</div>
                    </div>
                    <div className="precon-actions">
                      <button className={selected ? "on" : ""} onClick={() => setOpponent({ type: "precon_deck", precon_id: p.precon_id, name: p.name })}>
                        {selected ? "Opponent ✓" : "Opponent"}
                      </button>
                      <button className="primary" title={`Play this precon yourself vs ${opponentLabel(opponent)}`} onClick={() => onPlayPrecon(p.precon_id)}>
                        Play it
                      </button>
                    </div>
                  </div>
                );
              })}
          </div>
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
