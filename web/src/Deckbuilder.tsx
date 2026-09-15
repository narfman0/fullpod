import { useEffect, useMemo, useState } from "react";
import { getDeck, getPrintings, saveDeck, searchCards } from "./api";
import { CardImage } from "./CardImage";
import { ManaText } from "./ManaText";
import type { BracketEstimate, Card, Deck, DeckCard, Printing } from "./types";

const PIP: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function groupByType(cards: Map<string, Card>, main: DeckCard[]) {
  const groups: Record<string, DeckCard[]> = {};
  const order = ["Creature", "Planeswalker", "Instant", "Sorcery", "Artifact", "Enchantment", "Battle", "Land", "Other"];
  for (const dc of main) {
    const t = cards.get(dc.name)?.type_line ?? "";
    const bucket = order.find((o) => t.includes(o)) ?? "Other";
    (groups[bucket] ??= []).push(dc);
  }
  return order.filter((o) => groups[o]).map((o) => [o, groups[o]] as const);
}

export function Deckbuilder({
  deckId,
  onClose,
  onPlay,
}: {
  deckId: string | null;
  onClose: () => void;
  onPlay: (deckId: string) => void;
}) {
  const [name, setName] = useState("New deck");
  const [main, setMain] = useState<DeckCard[]>([]);
  const [commanders, setCommanders] = useState<string[]>([]);
  const [cardInfo, setCardInfo] = useState<Map<string, Card>>(new Map());
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Card[]>([]);
  const [savedId, setSavedId] = useState<string | null>(deckId);
  const [bracket, setBracket] = useState<BracketEstimate | null>(null);
  // Printing picker: which deck line is open, and its printings.
  const [picking, setPicking] = useState<{ name: string; printings: Printing[] | null } | null>(null);
  const [busy, setBusy] = useState(false);
  // Narrow screens show one panel at a time (CSS ignores this on desktop).
  const [tab, setTab] = useState<"search" | "deck">("search");
  const debounced = useDebounced(query, 250);

  // Load an existing deck for editing.
  useEffect(() => {
    if (!deckId) return;
    getDeck(deckId).then(async (d: Deck) => {
      setName(d.name);
      setMain(d.mainboard);
      setCommanders(d.commanders);
      setSavedId(d.deck_id);
      setBracket(d.validation?.bracket ?? null);
      setWarnings(d.validation?.warnings ?? []);
      const names = [...d.mainboard.map((c) => c.name), ...d.commanders];
      const info = new Map<string, Card>();
      const found = await Promise.all(names.slice(0, 400).map((n) => searchCards(n).then((r) => r[0]).catch(() => null)));
      found.forEach((c) => c && info.set(c.name, c));
      setCardInfo(info);
    });
  }, [deckId]);

  useEffect(() => {
    let live = true;
    searchCards(debounced).then((r) => live && setResults(r));
    return () => {
      live = false;
    };
  }, [debounced]);

  const learn = (c: Card) => setCardInfo((m) => (m.has(c.name) ? m : new Map(m).set(c.name, c)));

  const addCard = (c: Card) => {
    learn(c);
    setMain((prev) => {
      const existing = prev.find((d) => d.name === c.name);
      if (existing) return prev.map((d) => (d.name === c.name ? { ...d, count: d.count + 1 } : d));
      return [...prev, { name: c.name, count: 1 }];
    });
  };
  const openPrintings = async (nm: string) => {
    const info = cardInfo.get(nm);
    if (!info) return;
    setPicking({ name: nm, printings: null });
    try {
      setPicking({ name: nm, printings: await getPrintings(info.oracle_id) });
    } catch {
      setPicking(null);
    }
  };
  const choosePrinting = (nm: string, p: Printing | null) =>
    setMain((prev) =>
      prev.map((d) =>
        d.name === nm
          ? p
            ? { ...d, set_code: p.set, collector_number: p.collector_number, image: p.image, image_small: p.image_small }
            : { name: d.name, count: d.count }
          : d,
      ),
    );

  const changeCount = (nm: string, delta: number) =>
    setMain((prev) => prev.flatMap((d) => (d.name === nm ? (d.count + delta <= 0 ? [] : [{ ...d, count: d.count + delta }]) : [d])));
  const setCommander = (c: Card) => {
    learn(c);
    setCommanders((prev) => (prev.includes(c.name) ? prev : [c.name]));
  };

  const total = main.reduce((s, d) => s + d.count, 0) + commanders.length;
  // Mana curve of nonland cards by mana value (0…7+), from the cards we know about.
  const curve = useMemo(() => {
    const buckets = new Array<number>(8).fill(0);
    let known = 0;
    for (const dc of main) {
      const c = cardInfo.get(dc.name);
      if (!c || c.type_line.includes("Land")) continue;
      known += dc.count;
      buckets[Math.min(7, Math.max(0, Math.round(c.cmc)))] += dc.count;
    }
    return { buckets, known, max: Math.max(1, ...buckets) };
  }, [main, cardInfo]);

  const colorCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const dc of main) for (const col of cardInfo.get(dc.name)?.color_identity ?? []) counts[col] = (counts[col] ?? 0) + dc.count;
    return counts;
  }, [main, cardInfo]);

  const [warnings, setWarnings] = useState<string[]>([]);
  const persist = async (): Promise<string> => {
    setBusy(true);
    try {
      const saved = await saveDeck({ deck_id: savedId ?? undefined, name, mainboard: main, commanders });
      setSavedId(saved.deck_id);
      setBracket(saved.validation?.bracket ?? null);
      setWarnings(saved.validation?.warnings ?? []);
      return saved.deck_id;
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`deckbuilder tab-${tab}`}>
      <header className="db-header">
        <button className="link db-back" onClick={onClose}>← Decks</button>
        <input className="deck-name" value={name} onChange={(e) => setName(e.target.value)} />
        <span className="count-pill">
          {total} cards
          {bracket && (
            <span className="bracket-pill" title={bracket.reasons.join("; ")}>
              {" "}· bracket {bracket.bracket} ({bracket.label}) · {bracket.game_changers.length} GC
            </span>
          )}
        </span>
        <div className="colors">
          {Object.entries(colorCounts).map(([c, n]) => (
            <span key={c} className="pip" style={{ background: PIP[c] ?? "#ccc" }}>{n}</span>
          ))}
        </div>
        {warnings.length > 0 && (
          <span className="deck-warnings" title={warnings.join("\n")}>⚠ {warnings.length === 1 ? warnings[0] : `${warnings.length} issues`}</span>
        )}
        <button className="db-save" disabled={busy} onClick={persist}>{busy ? "Saving…" : "Save"}</button>
        <button className="primary db-play" disabled={busy || total === 0} onClick={async () => onPlay(await persist())}>
          Save &amp; Play
        </button>
        <div className="db-tabs">
          <button className={tab === "search" ? "on" : ""} onClick={() => setTab("search")}>Search</button>
          <button className={tab === "deck" ? "on" : ""} onClick={() => setTab("deck")}>Deck ({total})</button>
        </div>
      </header>

      <div className="db-body">
        <section className="db-search">
          <input autoFocus={window.matchMedia("(min-width: 761px)").matches} placeholder="Search cards…" value={query} onChange={(e) => setQuery(e.target.value)} />
          <div className="search-results">
            {results.map((c) => (
              <div key={c.oracle_id} className="result">
                <CardImage src={c.image_small} name={c.name} size="small" />
                <div className="result-actions">
                  <div className="result-name">{c.name} <span className="muted"><ManaText text={c.mana_cost} /></span></div>
                  <div className="result-buttons">
                    <button onClick={() => addCard(c)}>+ Add</button>
                    {c.type_line.includes("Legendary") && c.type_line.includes("Creature") && (
                      <button onClick={() => setCommander(c)}>★ Commander</button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="db-list">
          {curve.known > 0 && (
            <div className="curve" title="Nonland cards by mana value">
              {curve.buckets.map((n, i) => (
                <div key={i} className="curve-col">
                  <div className="curve-n">{n || ""}</div>
                  <div className="curve-bar" style={{ height: `${Math.round((n / curve.max) * 44)}px` }} />
                  <div className="curve-x">{i === 7 ? "7+" : i}</div>
                </div>
              ))}
              <div className="curve-meta muted">
                avg {(
                  curve.buckets.reduce((s, n, i) => s + n * i, 0) / curve.known
                ).toFixed(2)} · {curve.known} nonland
              </div>
            </div>
          )}
          {commanders.length > 0 && (
            <div className="type-group">
              <h3>Commander</h3>
              {commanders.map((nm) => (
                <div key={nm} className="deck-line">
                  <span className="cmd-star">★</span>
                  <span className="line-name">{nm}</span>
                  <button className="x" onClick={() => setCommanders((p) => p.filter((c) => c !== nm))}>×</button>
                </div>
              ))}
            </div>
          )}
          {groupByType(cardInfo, main).map(([type, cards]) => (
            <div key={type} className="type-group">
              <h3>{type} ({cards.reduce((s, d) => s + d.count, 0)})</h3>
              {cards.map((dc) => (
                <div key={dc.name} className="deck-line">
                  <button className="step" onClick={() => changeCount(dc.name, -1)}>−</button>
                  <span className="line-count">{dc.count}</span>
                  <button className="step" onClick={() => changeCount(dc.name, +1)}>+</button>
                  <span className="line-name" title={cardInfo.get(dc.name)?.type_line}>{dc.name}</span>
                  <button
                    className={`link printing-badge ${dc.set_code ? "chosen" : ""}`}
                    title={dc.set_code ? `Printing: ${dc.set_code} ${dc.collector_number} — click to change` : "Choose a printing"}
                    onClick={() => openPrintings(dc.name)}
                  >
                    {dc.set_code ? `${dc.set_code} ${dc.collector_number}` : "art"}
                  </button>
                </div>
              ))}
            </div>
          ))}
          {total === 0 && <p className="muted">Search on the left and add cards to build your deck.</p>}
        </section>
      </div>

      {picking && (
        <div className="sheet-backdrop" onClick={() => setPicking(null)}>
          <div className="sheet printings" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={`Printings of ${picking.name}`}>
            <div className="sheet-grip" />
            <div className="sheet-title">
              <span className="sheet-name">{picking.name}</span>
              <span className="muted">{picking.printings ? `${picking.printings.length} printings` : "loading…"}</span>
            </div>
            <div className="printing-grid">
              {picking.printings === null && <div className="spinner" />}
              {picking.printings?.map((p) => {
                const current = main.find((d) => d.name === picking.name);
                const on = current?.set_code === p.set && current?.collector_number === p.collector_number;
                return (
                  // A div, not a <button>: Chrome won't grow a button to fit an
                  // aspect-ratio image, so the thumbnails overflowed on phones.
                  <div
                    key={`${p.set}-${p.collector_number}`}
                    role="button"
                    tabIndex={0}
                    className={`printing ${on ? "on" : ""}`}
                    title={`${p.set_name} (${p.set}) #${p.collector_number} · ${p.released_at}${p.artist ? ` · ${p.artist}` : ""}${p.digital ? " · digital" : ""}`}
                    onClick={() => { choosePrinting(picking.name, p); setPicking(null); }}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { choosePrinting(picking.name, p); setPicking(null); } }}
                  >
                    <CardImage src={p.image_small} name={`${p.set} ${p.collector_number}`} size="normal" />
                    <span className="printing-label">{p.set} {p.collector_number}{p.digital ? " ⓓ" : ""}{p.full_art ? " ★" : ""}</span>
                  </div>
                );
              })}
            </div>
            <div className="wizard-foot">
              <button onClick={() => { choosePrinting(picking.name, null); setPicking(null); }}>Default art</button>
              <button className="primary" onClick={() => setPicking(null)}>Close</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
