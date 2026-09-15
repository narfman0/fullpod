import { useEffect, useState } from "react";
import { createGame, deleteAIDeck, deleteDeck, generateAIDeck, getUsage, listAIDecks, listDecks, listPrecons, saveDeck } from "./api";
import type { GameSetup } from "./NewGame";
import type { AIDeckSummary, DeckSummary, Precon, UsageSummary } from "./types";

const COLORS: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };
const BRACKETS: Record<number, string> = { 1: "Exhibition", 2: "Core", 3: "Upgraded", 4: "Optimized", 5: "cEDH" };

export function Lobby({
  playerName,
  setPlayerName,
  onNewGame,
  onEdit,
  onNew,
}: {
  playerName: string;
  setPlayerName: (name: string) => void;
  onNewGame: (initial?: Partial<GameSetup>) => void;
  onEdit: (deckId: string) => void;
  onNew: () => void;
}) {
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [aiDecks, setAiDecks] = useState<AIDeckSummary[]>([]);
  const [precons, setPrecons] = useState<Precon[]>([]);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [preconFilter, setPreconFilter] = useState("");
  const [preconsOpen, setPreconsOpen] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [paste, setPaste] = useState("");
  const [pasteName, setPasteName] = useState("Pasted deck");
  const [genBracket, setGenBracket] = useState(2);
  const [genCommander, setGenCommander] = useState("");
  const [generating, setGenerating] = useState(false);
  const [genError, setGenError] = useState<string | null>(null);

  const refresh = () =>
    Promise.all([listDecks().then(setDecks), listAIDecks().then(setAiDecks), listPrecons().then(setPrecons), getUsage().then(setUsage).catch(() => {})]);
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
      await generateAIDeck(genBracket, genCommander.trim() || undefined);
      await refresh();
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
        {usage && (
          <span
            className={`usage-pill ${usage.over_budget ? "over" : usage.budget_warning ? "warn" : ""}`}
            title={`month $${usage.month_usd.toFixed(2)} · all time $${usage.total_usd.toFixed(2)} · ${usage.calls} calls · ${Object.entries(usage.by_kind).map(([k, v]) => `${k} $${v.toFixed(2)}`).join(", ")}`}
          >
            today ${usage.today_usd.toFixed(2)}
            {usage.daily_budget_usd !== null ? ` of $${usage.daily_budget_usd.toFixed(2)}` : ""}
            {usage.cache_hit_rate !== null ? ` · cache ${Math.round(usage.cache_hit_rate * 100)}%` : ""}
            {usage.cache_warning ? " ⚠" : ""}
          </span>
        )}
      </div>

      <div className="lobby-actions">
        <button className="primary" onClick={() => onNewGame()}>▶ New game</button>
        <button onClick={onNew}>+ New deck</button>
        <button onClick={() => setPasteOpen((v) => !v)}>Paste a decklist</button>
        <button className="ghost" onClick={() => onNewGame({ seat: { kind: "random" }, opponents: [{ kind: "random" }] })}>Quick game</button>
        <button className="ghost" title="You (random precon) vs XMage's built-in AI — free, no LLM" onClick={() => onNewGame({ seat: { kind: "random" }, opponents: [{ kind: "random", cpu: true }] })}>Free practice</button>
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

      <h2 className="decks-title">AI decks</h2>
      <p className="muted opp-current">Generated opponents, kept forever. Pick them in New game → Opponents → Generated…</p>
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
                return (
                  <div key={d.deck_id} className="ai-deck">
                    <div className="ai-deck-main" onClick={() => onNewGame({ opponents: [{ kind: "ai_deck", deck_id: d.deck_id, name: d.name }] })} title="New game against this deck">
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
                    <button className="x" title="Delete this AI deck" onClick={async () => { await deleteAIDeck(d.deck_id); await refresh(); }}>×</button>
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
                return (
                  <div key={p.precon_id} className="precon">
                    <div className="ai-deck-main" title={p.strategy}>
                      <div className="ai-deck-name">
                        {p.name}
                        <span className="pips">
                          {[...p.colors].map((c) => (
                            <span key={c} className="pip pip-sm" style={{ background: COLORS[c] ?? "#ccc" }} />
                          ))}
                        </span>
                      </div>
                      <div className="ai-deck-meta">{p.commander ? `★ ${p.commander}` : "commander unknown"} · {p.card_count} cards</div>
                    </div>
                    <div className="precon-actions">
                      <button title="New game against this precon" onClick={() => onNewGame({ opponents: [{ kind: "precon", precon_id: p.precon_id, name: p.name }] })}>
                        vs it
                      </button>
                      <button className="primary" title="New game piloting this precon" onClick={() => onNewGame({ seat: { kind: "precon", precon_id: p.precon_id, name: p.name } })}>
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
              <button className="primary" onClick={() => onNewGame({ seat: { kind: "deck", deck_id: d.deck_id, name: d.name } })}>Play</button>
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
