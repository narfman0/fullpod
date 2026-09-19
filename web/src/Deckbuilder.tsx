import { useEffect, useMemo, useState } from "react";
import { getAIDeck, getCardByName, getDeck, getPrecon, getPrintings, parseDeckText, saveDeck, searchCards } from "./api";
import { CardImage } from "./CardImage";
import { ManaText } from "./ManaText";
import { StrengthenSheet } from "./Strengthen";
import type { SeatChoice } from "./NewGame";
import type { BracketEstimate, Card, Deck, DeckCard, Printing } from "./types";

/** What the builder has open. `deck` is one of your decks — the editor, a null
 *  id being a brand-new one; a precon or a generated deck opens read-only: you
 *  look at the list, then Clone it into your decks or Play it
 *  (`docs/decks.md` "Opening a deck read-only"). */
export type DeckSource =
  | { kind: "deck"; deck_id: string | null }
  | { kind: "precon"; precon_id: string }
  | { kind: "ai_deck"; deck_id: string };

/** A chosen printing carried over from a previous line of the same name (a bulk
 *  edit that didn't re-specify one, a legendary promoted to commander). */
function withArtFrom(d: DeckCard, prev: DeckCard | undefined): DeckCard {
  if (d.set_code || !prev?.set_code) return d;
  return { ...d, set_code: prev.set_code, collector_number: prev.collector_number, image: prev.image, image_small: prev.image_small };
}

/** The list itself — counts and names, printings and deck name aside. Two lists
 * with the same signature are the same deck to the server, which keys the
 * strengthen report by exactly this (docs/deck-strengthen.md). */
function listSignature(mainboard: DeckCard[], commanders: DeckCard[]): string {
  return [...mainboard, ...commanders].map((c) => `${c.count} ${c.name}`).sort().join("|");
}

const PIP: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Card info for deck lines, keyed by the name the deck line uses. Exact lookup,
 * never search: the top search hit for "Sol Ring" is "Ring Out", and keying the
 * result by the card that came back leaves the line with no type (so it lands in
 * "Other"), no art, and no mana value. Names the index can't resolve are dropped
 * — `validation.unresolved` already flags those. */
async function infoByDeckName(names: string[]): Promise<[string, Card][]> {
  const found = await Promise.all(
    names.slice(0, 400).map((n) => getCardByName(n).then((c) => [n, c] as [string, Card]).catch(() => null)),
  );
  return found.filter((e): e is [string, Card] => e !== null);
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
  source,
  onClose,
  onPlay,
  onClone,
  openStrengthen = false,
}: {
  source: DeckSource;
  onClose: () => void;
  /** Opened from Strengthen in the Decks tab: the sheet is up on arrival. */
  openStrengthen?: boolean;
  /** Play this deck: the wizard opens with it in your seat. */
  onPlay: (seat: SeatChoice) => void;
  /** A precon or generated deck cloned into your decks: reopen as the copy, editable. */
  onClone: (deckId: string) => void;
}) {
  // A deck that isn't yours is a view, not an editor: no search panel, no bulk
  // edit, no control that changes the list, no Save.
  const readOnly = source.kind !== "deck";
  const [name, setName] = useState("New deck");
  const [main, setMain] = useState<DeckCard[]>([]);
  // Commanders are deck lines too (count 1), so a commander carries a chosen printing.
  const [commanders, setCommanders] = useState<DeckCard[]>([]);
  const [cardInfo, setCardInfo] = useState<Map<string, Card>>(new Map());
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Card[]>([]);
  const [savedId, setSavedId] = useState<string | null>(source.kind === "deck" ? source.deck_id : null);
  // The list as it was last loaded or saved. Strengthen reads the *stored*
  // deck, so its report is about this, not about unsaved edits.
  const [savedList, setSavedList] = useState<string | null>(null);
  const [bracket, setBracket] = useState<BracketEstimate | null>(null);
  // What the deck is for, in its own words: a precon's strategy line, a
  // generated deck's archetype. Shown under the name in the view.
  const [note, setNote] = useState("");
  // Printing picker: which deck line is open, and its printings.
  const [picking, setPicking] = useState<{ name: string; printings: Printing[] | null } | null>(null);
  const [busy, setBusy] = useState(false);
  // A load or a clone that came back an error (a deck deleted in another
  // tab, the server down): the view says so instead of loading forever.
  const [loadError, setLoadError] = useState("");
  // Narrow screens show one panel at a time (CSS ignores this on desktop).
  const [tab, setTab] = useState<"search" | "deck">("search");
  // Deck panel: card images (default) or the compact list; remembered per browser.
  const [view, setView] = useState<"cards" | "list">(() => {
    try {
      return localStorage.getItem("fullpod.deckView") === "list" ? "list" : "cards";
    } catch {
      return "cards";
    }
  });
  const switchView = (v: "cards" | "list") => {
    setView(v);
    try {
      localStorage.setItem("fullpod.deckView", v);
    } catch {
      /* ignore */
    }
  };
  // Bulk edit (Moxfield-style): the whole list as text, applied to the editor state.
  const [bulk, setBulk] = useState<null | { text: string; busy: boolean; unknown: string[] }>(null);
  // Tapped card tile: a sheet with count / art / remove / commander controls.
  const [focusCard, setFocusCard] = useState<string | null>(null);
  // "Make this deck stronger" (docs/deck-strengthen.md): the sheet, and the
  // swaps applied from it so far (by the card that went out).
  const [strengthening, setStrengthening] = useState(openStrengthen);
  const [swapped, setSwapped] = useState<Set<string>>(new Set());
  const debounced = useDebounced(query, 250);

  // Load what's open: your deck to edit, a precon or a generated deck to look at.
  useEffect(() => {
    setLoadError("");
    const failed = (e: unknown) => setLoadError(String(e));
    const show = async (d: { name: string; mainboard: DeckCard[]; commanders: DeckCard[] }) => {
      setName(d.name);
      setMain(d.mainboard);
      setCommanders(d.commanders);
      const names = [...d.mainboard, ...d.commanders].map((c) => c.name);
      setCardInfo(new Map(await infoByDeckName(names)));
    };
    const fromDeck = (d: Deck) => {
      setSavedId(d.deck_id);
      setSavedList(listSignature(d.mainboard, d.commanders));
      setBracket(d.validation?.bracket ?? null);
      setWarnings(d.validation?.warnings ?? []);
      setUnsupported(new Set(d.validation?.unsupported ?? []));
      setUnknownNames(new Set(d.validation?.unresolved ?? []));
      return show(d);
    };
    if (source.kind === "deck") {
      if (source.deck_id) void getDeck(source.deck_id).then(fromDeck).catch(failed);
    } else if (source.kind === "precon") {
      // The precon parsed and validated like a deck (`GET /api/precons/{id}`).
      void getPrecon(source.precon_id)
        .then((p) => {
          setNote(p.strategy);
          return fromDeck(p);
        })
        .catch(failed);
    } else {
      void getAIDeck(source.deck_id)
        .then((r) => {
          setNote(r.archetype);
          setBracket(r.estimate ?? null);
          // The commander is one of `cards` too (`deck_gen.entries_to_deck`);
          // the panel wants it in the command zone, not twice.
          return show({
            name: r.name,
            mainboard: r.cards.filter((c) => c.name !== r.commander),
            commanders: [{ name: r.commander, count: 1 }],
          });
        })
        .catch(failed);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source.kind, source.kind === "precon" ? source.precon_id : source.deck_id]);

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
  // Applies to whichever list holds the name — a commander picks art like any line.
  const choosePrinting = (nm: string, p: Printing | null) => {
    const apply = (prev: DeckCard[]) =>
      prev.map((d) =>
        d.name === nm
          ? p
            ? { ...d, set_code: p.set, collector_number: p.collector_number, image: p.image, image_small: p.image_small }
            : { name: d.name, count: d.count }
          : d,
      );
    setMain(apply);
    setCommanders(apply);
  };

  const changeCount = (nm: string, delta: number) =>
    setMain((prev) => prev.flatMap((d) => (d.name === nm ? (d.count + delta <= 0 ? [] : [{ ...d, count: d.count + delta }]) : [d])));
  /** One swap from the strengthen report: `out` loses a copy, `in` gains one.
   *  It edits what is open, like any other edit — nothing is saved until you
   *  press Save, and the estimate re-reads the list when you do. */
  const applySwap = async (out: string, into: string) => {
    setMain((prev) => {
      const without = prev.flatMap((d) => (d.name === out ? (d.count <= 1 ? [] : [{ ...d, count: d.count - 1 }]) : [d]));
      return without.some((d) => d.name === into)
        ? without.map((d) => (d.name === into ? { ...d, count: d.count + 1 } : d))
        : [...without, { name: into, count: 1 }];
    });
    setSwapped((s) => new Set(s).add(out));
    if (!cardInfo.has(into)) {
      const found = await infoByDeckName([into]);
      setCardInfo((m) => {
        const next = new Map(m);
        for (const [n, c] of found) next.set(n, c);
        return next;
      });
    }
  };
  const setCommander = (c: Card) => {
    learn(c);
    // A legendary already in the deck with chosen art keeps it as commander.
    const line = withArtFrom({ name: c.name, count: 1 }, main.find((d) => d.name === c.name));
    setCommanders((prev) => (prev.some((d) => d.name === c.name) ? prev : [line]));
  };
  const unsetCommander = (nm: string) => setCommanders((p) => p.filter((c) => c.name !== nm));

  const lineText = (d: DeckCard) => `${d.count} ${d.name}${d.set_code && d.collector_number ? ` (${d.set_code}) ${d.collector_number}` : ""}`;
  const openBulk = () =>
    setBulk({ text: [...main.map(lineText), ...(commanders.length ? ["", ...commanders.map(lineText)] : [])].join("\n"), busy: false, unknown: [] });
  const applyBulk = async () => {
    if (!bulk) return;
    setBulk({ ...bulk, busy: true });
    try {
      const parsed = await parseDeckText(bulk.text);
      // Keep chosen art for lines the text didn't re-specify.
      const prevByName = new Map([...main, ...commanders].map((d) => [d.name, d]));
      const merged = parsed.mainboard.map((d) => withArtFrom(d, prevByName.get(d.name)));
      const cmds = parsed.commanders.map((d) => withArtFrom(d, prevByName.get(d.name)));
      setMain(merged);
      setCommanders(cmds);
      const names = [...merged, ...cmds].map((c) => c.name).filter((n) => !cardInfo.has(n));
      const found = await infoByDeckName(names);
      setCardInfo((m) => {
        const next = new Map(m);
        for (const [n, c] of found) next.set(n, c);
        return next;
      });
      if (parsed.unknown.length) setBulk({ ...bulk, busy: false, unknown: parsed.unknown });
      else setBulk(null);
    } catch (e) {
      setBulk({ ...bulk, busy: false, unknown: [String(e)] });
    }
  };
  const imageFor = (dc: DeckCard) => dc.image_small ?? cardInfo.get(dc.name)?.image_small;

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

  // Edited since the last save: the stored list is no longer the open one.
  const unsaved = savedList !== null && savedList !== listSignature(main, commanders);
  const [warnings, setWarnings] = useState<string[]>([]);
  // Cards the game engine can't load yet (validation); badged on tiles/lines.
  const [unsupported, setUnsupported] = useState<Set<string>>(new Set());
  // Names no card matches at all (a typo): the game won't start with them.
  const [unknownNames, setUnknownNames] = useState<Set<string>>(new Set());
  const persist = async (): Promise<string> => {
    setBusy(true);
    try {
      const saved = await saveDeck({ deck_id: savedId ?? undefined, name, mainboard: main, commanders });
      setSavedId(saved.deck_id);
      setSavedList(listSignature(main, commanders));
      setBracket(saved.validation?.bracket ?? null);
      setWarnings(saved.validation?.warnings ?? []);
      setUnsupported(new Set(saved.validation?.unsupported ?? []));
      setUnknownNames(new Set(saved.validation?.unresolved ?? []));
      return saved.deck_id;
    } finally {
      setBusy(false);
    }
  };

  // The view's two buttons. Clone copies the list into your decks and reopens
  // here as that copy — "clone from there" means you are looking at your own
  // deck the moment you press it. Play seats this deck as yours; playing
  // *against* a deck is the wizard's Opponents step.
  const clone = async () => {
    if (source.kind === "deck") return;
    setBusy(true);
    setLoadError("");
    try {
      const saved = await saveDeck(
        source.kind === "precon" ? { precon_id: source.precon_id, name: `${name} (copy)` } : { ai_deck_id: source.deck_id, name: `${name} (copy)` },
      );
      onClone(saved.deck_id);
    } catch (e) {
      setLoadError(String(e));
    } finally {
      setBusy(false);
    }
  };
  const playThis = () => {
    if (source.kind === "precon") onPlay({ kind: "precon", precon_id: source.precon_id, name });
    else if (source.kind === "ai_deck") onPlay({ kind: "ai_deck", deck_id: source.deck_id, name });
  };

  return (
    <div className={`deckbuilder tab-${readOnly ? "deck" : tab}${readOnly ? " db-view" : ""}`}>
      <header className="db-header">
        <button className="link db-back" onClick={onClose}>← Decks</button>
        {readOnly ? <span className="deck-name">{name}</span> : <input className="deck-name" value={name} onChange={(e) => setName(e.target.value)} />}
        <span className="count-pill">
          {total} cards
          {bracket && (
            <span className="bracket-pill" title={bracket.reasons.join("; ")}>
              {" "}· bracket {bracket.bracket} ({bracket.label}) · {bracket.game_changers.length} GC
            </span>
          )}
        </span>
        {readOnly && note && <span className="muted db-note" title={note}>{note}</span>}
        <div className="colors">
          {Object.entries(colorCounts).map(([c, n]) => (
            <span key={c} className="pip" style={{ background: PIP[c] ?? "#ccc" }}>{n}</span>
          ))}
        </div>
        {warnings.length > 0 && (
          <span className="deck-warnings" title={warnings.join("\n")}>⚠ {warnings.length === 1 ? warnings[0] : `${warnings.length} issues`}</span>
        )}
        {loadError && <span className="db-error" title={loadError}>⚠ Couldn't load this deck — it may have been deleted.</span>}
        {readOnly ? (
          <>
            <button className="db-save" disabled={busy} title="Copy this list into your decks and edit it" onClick={clone}>
              {busy ? "Cloning…" : "Clone"}
            </button>
            <button className="primary db-play" disabled={busy || total === 0} title="New game with this deck in your seat" onClick={playThis}>
              Play
            </button>
          </>
        ) : (
          <>
            <button
              className="db-strengthen"
              disabled={busy || !savedId || unsaved}
              title={
                !savedId
                  ? "Save the deck first"
                  : unsaved
                    ? "Save your changes first — the read is of the deck as it is stored"
                    : "An AI read of this list: a few swaps you apply yourself"
              }
              onClick={() => setStrengthening(true)}
            >
              ✦ Strengthen
            </button>
            <button className="db-save" disabled={busy} onClick={persist}>{busy ? "Saving…" : "Save"}</button>
            <button className="primary db-play" disabled={busy || total === 0} onClick={async () => onPlay({ kind: "deck", deck_id: await persist(), name })}>
              Save &amp; Play
            </button>
            <div className="db-tabs">
              <button className={tab === "search" ? "on" : ""} onClick={() => setTab("search")}>Search</button>
              <button className={tab === "deck" ? "on" : ""} onClick={() => setTab("deck")}>Deck ({total})</button>
            </div>
          </>
        )}
      </header>

      <div className="db-body">
        {!readOnly && (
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
        )}

        <section className="db-list">
          <div className="db-toolbar">
            <div className="db-view">
              <button className={view === "cards" ? "on" : ""} onClick={() => switchView("cards")}>Cards</button>
              <button className={view === "list" ? "on" : ""} onClick={() => switchView("list")}>List</button>
            </div>
            {!readOnly && <button className="link" onClick={openBulk} title="Edit the whole list as text, Moxfield-style">✎ Edit as text</button>}
          </div>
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
              {view === "cards" ? (
                <div className="card-grid">
                  {commanders.map((dc) => (
                    <div key={dc.name} className="card-tile" role="button" tabIndex={0} title={dc.name} onClick={() => setFocusCard(dc.name)} onKeyDown={(e) => e.key === "Enter" && setFocusCard(dc.name)}>
                      <CardImage src={imageFor(dc)} name={dc.name} size="normal" />
                      <span className="tile-badge tile-cmd">★</span>
                      {dc.set_code && <span className="tile-set">{dc.set_code}</span>}
                    </div>
                  ))}
                </div>
              ) : (
                commanders.map((dc) => (
                  <div key={dc.name} className="deck-line">
                    <span className="cmd-star">★</span>
                    <span className="line-name">{dc.name}</span>
                    {!readOnly && (
                      <>
                        <button
                          className={`link printing-badge ${dc.set_code ? "chosen" : ""}`}
                          title={dc.set_code ? `Printing: ${dc.set_code} ${dc.collector_number} — click to change` : "Choose a printing"}
                          onClick={() => openPrintings(dc.name)}
                        >
                          {dc.set_code ? `${dc.set_code} ${dc.collector_number}` : "art"}
                        </button>
                        <button className="x" onClick={() => unsetCommander(dc.name)}>×</button>
                      </>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
          {groupByType(cardInfo, main).map(([type, cards]) => (
            <div key={type} className="type-group">
              <h3>{type} ({cards.reduce((s, d) => s + d.count, 0)})</h3>
              {view === "cards" && (
                <div className="card-grid">
                  {cards.map((dc) => (
                    <div key={dc.name} className="card-tile" role="button" tabIndex={0} title={dc.name} onClick={() => setFocusCard(dc.name)} onKeyDown={(e) => e.key === "Enter" && setFocusCard(dc.name)}>
                      <CardImage src={imageFor(dc)} name={dc.name} size="normal" />
                      {dc.count > 1 && <span className="tile-badge">×{dc.count}</span>}
                      {unsupported.has(dc.name) && <span className="tile-badge tile-bad" title="Not in the game engine yet — the deck won't load with it">⚠ no engine</span>}
                      {unknownNames.has(dc.name) && <span className="tile-badge tile-bad" title="No card by this name — check the spelling; the game won't start with it">⚠ unknown card</span>}
                      {dc.set_code && <span className="tile-set">{dc.set_code}</span>}
                    </div>
                  ))}
                </div>
              )}
              {view === "list" && cards.map((dc) => (
                <div key={dc.name} className="deck-line">
                  {!readOnly && <button className="step" onClick={() => changeCount(dc.name, -1)}>−</button>}
                  <span className="line-count">{dc.count}</span>
                  {!readOnly && <button className="step" onClick={() => changeCount(dc.name, +1)}>+</button>}
                  <span className="line-name" title={cardInfo.get(dc.name)?.type_line}>{dc.name}{unsupported.has(dc.name) && <span className="line-bad" title="Not in the game engine yet"> ⚠</span>}{unknownNames.has(dc.name) && <span className="line-bad" title="No card by this name — check the spelling"> ⚠</span>}</span>
                  {!readOnly && (
                    <button
                      className={`link printing-badge ${dc.set_code ? "chosen" : ""}`}
                      title={dc.set_code ? `Printing: ${dc.set_code} ${dc.collector_number} — click to change` : "Choose a printing"}
                      onClick={() => openPrintings(dc.name)}
                    >
                      {dc.set_code ? `${dc.set_code} ${dc.collector_number}` : "art"}
                    </button>
                  )}
                </div>
              ))}
            </div>
          ))}
          {total === 0 && !readOnly && <p className="muted">Search on the left and add cards to build your deck — or ✎ Edit as text and paste a list.</p>}
          {total === 0 && readOnly && !loadError && <p className="muted">Loading the list…</p>}
          {total === 0 && loadError && <p className="db-error">{loadError}</p>}
        </section>
      </div>

      {focusCard && (() => {
        // The mainboard line (count, remove) and/or the commander line; either carries art.
        const line = main.find((d) => d.name === focusCard);
        const cmd = commanders.find((d) => d.name === focusCard);
        const dc = line ?? cmd;
        const info = cardInfo.get(focusCard);
        const isCmd = !!cmd;
        return (
          <div className="sheet-backdrop" onClick={() => setFocusCard(null)}>
            <div className="sheet deck-card-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={focusCard}>
              <div className="sheet-grip" />
              <div className="sheet-body">
                <CardImage src={dc?.image ?? info?.image} name={focusCard} size="large" />
                <div className="sheet-text">
                  <div className="sheet-title">
                    <span className="sheet-name">{focusCard}</span>
                    <span className="sheet-cost"><ManaText text={info?.mana_cost ?? ""} /></span>
                  </div>
                  <div className="muted sheet-type">{info?.type_line ?? ""}</div>
                  {/* A view's card sheet is the card reader only: count, art and
                      commander controls belong to a deck you own. */}
                  {dc && !readOnly && (
                    <div className="tile-actions">
                      {line && (
                        <>
                          <button className="step" onClick={() => changeCount(line.name, -1)}>−</button>
                          <span className="line-count">{line.count}</span>
                          <button className="step" onClick={() => changeCount(line.name, +1)}>+</button>
                        </>
                      )}
                      <button onClick={() => { setFocusCard(null); openPrintings(dc.name); }}>{dc.set_code ? `Art: ${dc.set_code} ${dc.collector_number}` : "Choose art"}</button>
                    </div>
                  )}
                  {readOnly && line && line.count > 1 && <div className="muted">×{line.count} in the deck</div>}
                  {!readOnly && (
                    <div className="tile-actions">
                      {info?.type_line.includes("Legendary") && !isCmd && (
                        <button onClick={() => { setCommander(info); setFocusCard(null); }}>★ Make commander</button>
                      )}
                      {isCmd && <button onClick={() => { unsetCommander(focusCard); setFocusCard(null); }}>Remove as commander</button>}
                      {line && <button className="x" onClick={() => { setMain((p) => p.filter((d) => d.name !== line.name)); setFocusCard(null); }}>Remove from deck</button>}
                    </div>
                  )}
                  <div className="sheet-rules">
                    {(info?.oracle_text ?? "").split("\n").filter(Boolean).map((line, i) => (
                      <p key={i}><ManaText text={line} /></p>
                    ))}
                  </div>
                </div>
              </div>
              <button className="sheet-close" onClick={() => setFocusCard(null)}>Close</button>
            </div>
          </div>
        );
      })()}

      {bulk && (
        <div className="sheet-backdrop" onClick={() => !bulk.busy && setBulk(null)}>
          <div className="sheet bulk-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Edit deck as text">
            <div className="sheet-grip" />
            <div className="sheet-title">
              <span className="sheet-name">Edit as text</span>
              <span className="muted">one card per line · blank line, then the commander</span>
            </div>
            <textarea
              className="bulk-text"
              value={bulk.text}
              onChange={(e) => setBulk({ ...bulk, text: e.target.value })}
              spellCheck={false}
              placeholder={"1 Baleful Strix\n1 Sol Ring (CMM) 391\n…\n\n1 Your Commander"}
            />
            {bulk.unknown.length > 0 && <div className="gen-error">Not found: {bulk.unknown.join(", ")} — kept as typed; fix the spelling or remove them.</div>}
            <div className="wizard-foot">
              <button disabled={bulk.busy} onClick={() => setBulk(null)}>Cancel</button>
              <button className="primary" disabled={bulk.busy} onClick={applyBulk}>{bulk.busy ? "Applying…" : "Apply"}</button>
            </div>
          </div>
        </div>
      )}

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
      {strengthening && savedId && (
        <StrengthenSheet
          deckId={savedId}
          bracket={bracket?.bracket}
          applied={swapped}
          onApply={(out, into) => void applySwap(out, into)}
          onClose={() => setStrengthening(false)}
        />
      )}
    </div>
  );
}
