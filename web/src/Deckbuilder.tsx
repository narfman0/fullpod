import { useEffect, useMemo, useRef, useState } from "react";
import { deleteDeck, generateGameplan, getAIDeck, getCardByName, getDeck, getPrecon, getPrintings, linkMoxfield, parseDeckText, saveDeck, searchCards } from "./api";
import { CardImage } from "./CardImage";
import { place } from "./CardPeek";
import { ManaText } from "./ManaText";
import { reason } from "./reason";
import { StrengthenSheet } from "./Strengthen";
import type { SeatChoice } from "./NewGame";
import type { BracketEstimate, Card, Deck, DeckCard, DeckOrigin, Printing } from "./types";

/** What the builder has open. `deck` is one of your decks — the editor, a null
 *  id being a brand-new one; a precon or a generated deck opens read-only: you
 *  look at the list, then Clone it into your decks or Play it
 *  (`docs/decks.md` "Opening a deck read-only"). */
export type DeckSource =
  | { kind: "deck"; deck_id: string | null }
  | { kind: "precon"; precon_id: string }
  | { kind: "ai_deck"; deck_id: string };

/** The deck's lines live on one of two boards: the deck itself (the 100) or
 *  Considering — cards being thought about, outside it (`docs/decks.md`). */
type Board = "deck" | "considering";

const MOXFIELD_DECK_URL = "https://moxfield.com/decks/";
/** The gameplan's sections, as the model writes them (`gameplan.SECTIONS`): the
 *  scaffold a player starts from when they write their own. */
const PLAN_HEADINGS = [
  "Deck identity",
  "Win conditions",
  "Key pieces and engine",
  "Mulligan guide",
  "Sequencing by turn",
  "Tutor and search targets",
  "Interaction",
  "Don'ts",
];
const PLAN_TEMPLATE = PLAN_HEADINGS.map((h) => `## ${h}\n`).join("\n");
/** How many search hits the popup shows: a handful, not a panel. */
const HITS = 8;
/** A tile's hover preview (desktop only): the media it shows on, how long the
 *  mouse rests first, and the image's size (a card is 63 × 88). */
const PEEK_MEDIA = "(hover: hover) and (min-width: 761px)";
const PEEK_DELAY_MS = 350;
const PEEK_W = 300;
const PEEK_H = Math.round((PEEK_W * 88) / 63);

/** A chosen printing carried over from a previous line of the same name (a bulk
 *  edit that didn't re-specify one, a legendary promoted to commander). */
export function withArtFrom(d: DeckCard, prev: DeckCard | undefined): DeckCard {
  if (d.set_code || !prev?.set_code) return d;
  return { ...d, set_code: prev.set_code, collector_number: prev.collector_number, image: prev.image, image_small: prev.image_small };
}

/** Everything a save would change — counts, names, chosen printings, tags,
 *  on every board — so "unsaved" means exactly that. (Strengthen keys its
 *  report by the stored list on the server; this is only the editor's own
 *  dirty check.) */
function listSignature(mainboard: DeckCard[], commanders: DeckCard[], considering: DeckCard[]): string {
  const line = (c: DeckCard) =>
    `${c.count} ${c.name} (${c.set_code ?? ""}) ${c.collector_number ?? ""}${(c.tags ?? []).map((t) => ` #${t}`).join("")}`;
  return [mainboard, commanders, considering].map((b) => b.map(line).sort().join("|")).join("//");
}

/** A tag as typed, ready to store: trimmed, no leading `#`, no spaces (the
 *  text editor writes tags as `#word`, so a tag can't hold one). */
function cleanTag(raw: string): string {
  return raw.trim().replace(/^#+/, "").replace(/\s+/g, "-");
}

const PIP: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };

/** The phone breakpoint (deckbuilder.css), live: the toolbar folds into a
 *  ⋯ menu under it. */
const PHONE = "(max-width: 760px)";
function useMatch(query: string): boolean {
  const [on, setOn] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const onChange = () => setOn(mq.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, [query]);
  return on;
}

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

/** How lines sort within a type group: by mana value (the default) or by name. */
export type LineSort = "mv" | "name";

/** A group's lines in reading order. By mana value: nonlands from 0 up, then
 *  lands, then lines with no known mana value — each tier by name. */
export function sortLines(cards: Map<string, Card>, lines: DeckCard[], by: LineSort): DeckCard[] {
  const byName = (a: DeckCard, b: DeckCard) => a.name.localeCompare(b.name);
  if (by === "name") return [...lines].sort(byName);
  const key = (d: DeckCard): [number, number] => {
    const c = cards.get(d.name);
    if (!c || typeof c.cmc !== "number" || Number.isNaN(c.cmc)) return [2, 0];
    return [c.type_line.includes("Land") ? 1 : 0, c.cmc];
  };
  return [...lines].sort((a, b) => {
    const [ta, ma] = key(a);
    const [tb, mb] = key(b);
    return ta - tb || ma - mb || byName(a, b);
  });
}

function groupByType(cards: Map<string, Card>, main: DeckCard[], by: LineSort) {
  const groups: Record<string, DeckCard[]> = {};
  const order = ["Creature", "Planeswalker", "Instant", "Sorcery", "Artifact", "Enchantment", "Battle", "Land", "Other"];
  for (const dc of main) {
    const t = cards.get(dc.name)?.type_line ?? "";
    const bucket = order.find((o) => t.includes(o)) ?? "Other";
    (groups[bucket] ??= []).push(dc);
  }
  return order.filter((o) => groups[o]).map((o) => [o, sortLines(cards, groups[o], by)] as const);
}

/** The line's tags as small chips (list view, the sheet). */
function TagChips({ tags }: { tags?: string[] }) {
  if (!tags?.length) return null;
  return <>{tags.map((t) => <span key={t} className="tag-chip">{t}</span>)}</>;
}

export function Deckbuilder({
  source,
  flash,
  onClose,
  onPlay,
  onClone,
  llm = false,
}: {
  source: DeckSource;
  /** A one-line note the screen opens with — "Imported · 100 cards" from the
   *  lobby's paste box. It goes after a few seconds; nothing depends on it. */
  flash?: string;
  onClose: () => void;
  /** Play this deck: the wizard opens with it in your seat. */
  onPlay: (seat: SeatChoice) => void;
  /** A precon or generated deck cloned into your decks: reopen as the copy, editable. */
  onClone: (deckId: string) => void;
  /** LLM features are shown to this account (`/api/me.llm_visible`): the
   *  Gameplan tab and Strengthen. Without it neither is drawn at all. */
  llm?: boolean;
}) {
  // A deck that isn't yours is a view, not an editor: no search, no bulk
  // edit, no control that changes the list, no Save.
  const readOnly = source.kind !== "deck";
  const [name, setName] = useState("New deck");
  const [main, setMain] = useState<DeckCard[]>([]);
  // Commanders are deck lines too (count 1), so a commander carries a chosen printing.
  const [commanders, setCommanders] = useState<DeckCard[]>([]);
  // Considering (Moxfield's maybeboard): thought about, not in the deck.
  const [considering, setConsidering] = useState<DeckCard[]>([]);
  const [cardInfo, setCardInfo] = useState<Map<string, Card>>(new Map());
  // Search: a small field at the top of the list; the hits pop up under it.
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Card[]>([]);
  const [findOpen, setFindOpen] = useState(false);
  // A search is in flight (or the field is ahead of the debounce): "No card
  // matches." is the answer to a search that came back, never the gap before it (#85).
  const [inFlight, setInFlight] = useState(false);
  const [hit, setHit] = useState(0);
  const findRef = useRef<HTMLDivElement>(null);
  const [savedId, setSavedId] = useState<string | null>(source.kind === "deck" ? source.deck_id : null);
  // The list as it was last loaded or saved. Strengthen reads the *stored*
  // deck, so its report is about this, not about unsaved edits.
  const [savedList, setSavedList] = useState<string | null>(null);
  const [bracket, setBracket] = useState<BracketEstimate | null>(null);
  // Where the list is maintained when it isn't here (docs/decks.md "Moxfield
  // sync"), and the last word from a link or a sync.
  const [origin, setOrigin] = useState<DeckOrigin>({});
  const [linkNote, setLinkNote] = useState<string | null>(null);
  // The gameplan an AI pilot follows when it plays this deck (docs/decks.md
  // "Gameplan"): the text, the text as last saved, the list it was written
  // for and the list as stored — unequal when the deck changed since.
  const [plan, setPlan] = useState("");
  const [savedPlan, setSavedPlan] = useState<string | null>(null);
  const [planHash, setPlanHash] = useState("");
  const [listHash, setListHash] = useState("");
  const [planNote, setPlanNote] = useState<string | null>(null);
  // What the deck is for, in its own words: a precon's strategy line, a
  // generated deck's archetype. Shown under the name in the view.
  const [note, setNote] = useState("");
  // Printing picker: which deck line is open, and its printings.
  const [picking, setPicking] = useState<{ name: string; printings: Printing[] | null } | null>(null);
  const [busy, setBusy] = useState(false);
  // A load or a clone that came back an error (a deck deleted in another
  // tab, the server down): the view says so instead of loading forever.
  const [loadError, setLoadError] = useState("");
  // The note this screen opened with (an import from the lobby). It is a
  // flash, not state: it says what just happened and then goes.
  const [flashNote, setFlashNote] = useState<string | null>(flash ?? null);
  // Deck panel: card images (default), the compact list, or the gameplan;
  // the cards/list choice is remembered per browser.
  const [view, setView] = useState<"cards" | "list" | "plan">(() => {
    try {
      return localStorage.getItem("fullpod.deckView") === "list" ? "list" : "cards";
    } catch {
      return "cards";
    }
  });
  const switchView = (v: "cards" | "list" | "plan") => {
    setView(v);
    if (v === "plan") return;
    try {
      localStorage.setItem("fullpod.deckView", v);
    } catch {
      /* ignore */
    }
  };
  // Order within a type group, remembered per browser like the view.
  const [sort, setSort] = useState<LineSort>(() => {
    try {
      return localStorage.getItem("fullpod.deckSort") === "name" ? "name" : "mv";
    } catch {
      return "mv";
    }
  });
  const switchSort = (s: LineSort) => {
    setSort(s);
    try {
      localStorage.setItem("fullpod.deckSort", s);
    } catch {
      /* ignore */
    }
  };
  // One tag to show only the lines that carry it (docs/decks.md "Tags").
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  // Bulk edit (Moxfield-style): the whole list as text, applied to the editor state.
  const [bulk, setBulk] = useState<null | { text: string; busy: boolean; unknown: string[] }>(null);
  // Tapped card tile: a sheet with count / art / board / tags / commander controls.
  const [focus, setFocus] = useState<{ name: string; board: Board } | null>(null);
  const [tagDraft, setTagDraft] = useState("");
  // The last line taken out (Remove, or − to zero), where it was, for a few
  // seconds: "Undo" puts it back. One slot — a new removal replaces it.
  const [removed, setRemoved] = useState<{ line: DeckCard; board: Board; at: number } | null>(null);
  // Hovered tile's large image (desktop): one preview beside the tile, placed
  // from its rect when the timer fires; a leave, a click or a scroll ends it.
  const [peek, setPeek] = useState<{ name: string; src?: string; left: number; top: number } | null>(null);
  const peekTimer = useRef<number | null>(null);
  const unpeek = () => {
    if (peekTimer.current !== null) window.clearTimeout(peekTimer.current);
    peekTimer.current = null;
    setPeek(null);
  };
  const peekProps = (dc: DeckCard) => ({
    onMouseEnter: (e: React.MouseEvent<HTMLElement>) => {
      if (!window.matchMedia(PEEK_MEDIA).matches) return;
      const tile = e.currentTarget;
      const src = dc.image ?? cardInfo.get(dc.name)?.image;
      unpeek();
      peekTimer.current = window.setTimeout(() => {
        peekTimer.current = null;
        if (tile.isConnected) setPeek({ name: dc.name, src, ...place(tile.getBoundingClientRect(), PEEK_W, PEEK_H) });
      }, PEEK_DELAY_MS);
    },
    onMouseLeave: unpeek,
  });
  // The groups re-sort as card info arrives (mana-value order needs cmc), so
  // the tile under a resting pointer can change without a mouse event: a
  // preview or a pending one would then show the wrong card.
  useEffect(() => {
    if (peekTimer.current !== null) window.clearTimeout(peekTimer.current);
    peekTimer.current = null;
    setPeek(null);
  }, [cardInfo, sort]);
  useEffect(() => {
    if (!peek) return;
    const end = () => setPeek(null);
    window.addEventListener("scroll", end, true);
    return () => window.removeEventListener("scroll", end, true);
  }, [peek]);
  useEffect(() => () => {
    if (peekTimer.current !== null) window.clearTimeout(peekTimer.current);
  }, []);
  // "Make this deck stronger" (docs/deck-strengthen.md): the sheet, and the
  // swaps applied from it so far (by the card that went out).
  const [strengthening, setStrengthening] = useState(false);
  const [swapped, setSwapped] = useState<Set<string>>(new Set());
  // On a phone the toolbar links live in one ⋯ menu; this is whether it is open.
  const phone = useMatch(PHONE);
  const [moreOpen, setMoreOpen] = useState(false);
  const debounced = useDebounced(query, 250);
  const [warnings, setWarnings] = useState<string[]>([]);
  // The summary strip's "⚠ N issues" is a button; the list opens under the strip
  // (a hover title is invisible on a phone).
  const [warnOpen, setWarnOpen] = useState(false);
  const warnRef = useRef<HTMLDivElement>(null);
  const warnBtnRef = useRef<HTMLButtonElement>(null);
  // Cards the game engine can't load yet (validation); badged on tiles/lines.
  const [unsupported, setUnsupported] = useState<Set<string>>(new Set());
  // Names no card matches at all (a typo): the game won't start with them.
  const [unknownNames, setUnknownNames] = useState<Set<string>>(new Set());

  const learnAll = async (names: string[]) => {
    const found = await infoByDeckName(names.filter((n) => !cardInfo.has(n)));
    setCardInfo((m) => {
      const next = new Map(m);
      for (const [n, c] of found) next.set(n, c);
      return next;
    });
  };
  const show = async (d: { name: string; mainboard: DeckCard[]; commanders: DeckCard[]; considering?: DeckCard[] }) => {
    setName(d.name);
    setMain(d.mainboard);
    setCommanders(d.commanders);
    setConsidering(d.considering ?? []);
    const names = [...d.mainboard, ...d.commanders, ...(d.considering ?? [])].map((c) => c.name);
    setCardInfo(new Map(await infoByDeckName(names)));
  };
  /** One of your decks as the server holds it: the list, its validation, its link. */
  const fromDeck = (d: Deck) => {
    setSavedId(d.deck_id);
    setSavedList(listSignature(d.mainboard, d.commanders, d.considering ?? []));
    setBracket(d.validation?.bracket ?? null);
    setWarnings(d.validation?.warnings ?? []);
    setUnsupported(new Set(d.validation?.unsupported ?? []));
    setUnknownNames(new Set(d.validation?.unresolved ?? []));
    setOrigin(d.source ?? {});
    setPlan(d.gameplan ?? "");
    setSavedPlan(d.gameplan ?? "");
    setPlanHash(d.gameplan_hash ?? "");
    setListHash(d.list_hash ?? "");
    return show(d);
  };

  // Load what's open: your deck to edit, a precon or a generated deck to look at.
  useEffect(() => {
    setLoadError("");
    const failed = (e: unknown) => setLoadError(String(e));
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
          setPlan(r.gameplan ?? ""); // a golden deck's reviewed plan, read-only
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
    if (!flashNote) return;
    const t = setTimeout(() => setFlashNote(null), 6000);
    return () => clearTimeout(t);
  }, [flashNote]);

  useEffect(() => {
    if (!removed) return;
    const t = setTimeout(() => setRemoved(null), 6000);
    return () => clearTimeout(t);
  }, [removed]);

  useEffect(() => {
    let live = true;
    setInFlight(true);
    searchCards(debounced)
      .then((r) => {
        if (!live) return;
        setResults(r.slice(0, HITS));
        setHit(0);
      })
      .finally(() => {
        if (live) setInFlight(false);
      });
    return () => {
      live = false;
    };
  }, [debounced]);
  const searching = inFlight || query.trim() !== debounced.trim();
  // A click anywhere else closes the popup; the field keeps what was typed.
  useEffect(() => {
    if (!findOpen) return;
    const onDown = (e: MouseEvent) => {
      if (findRef.current && !findRef.current.contains(e.target as Node)) setFindOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [findOpen]);

  // The warnings panel closes on Escape or a click anywhere but it or its button.
  useEffect(() => {
    if (!warnOpen) return;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!warnRef.current?.contains(t) && !warnBtnRef.current?.contains(t)) setWarnOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setWarnOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [warnOpen]);

  // The ⋯ menu closes on a click outside it or on Escape.
  useEffect(() => {
    if (!moreOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!(e.target as Element).closest?.(".db-more-btn, .db-more-menu")) setMoreOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMoreOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [moreOpen]);

  const learn = (c: Card) => setCardInfo((m) => (m.has(c.name) ? m : new Map(m).set(c.name, c)));

  const addCard = (c: Card) => {
    learn(c);
    setMain((prev) => {
      const existing = prev.find((d) => d.name === c.name);
      if (existing) return prev.map((d) => (d.name === c.name ? { ...d, count: d.count + 1 } : d));
      return [...prev, { name: c.name, count: 1 }];
    });
  };
  /** A search hit chosen: into the deck, and the field is ready for the next one. */
  const pick = (c: Card) => {
    addCard(c);
    setQuery("");
    setResults([]);
    setFindOpen(false);
  };
  const onFindKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") {
      setFindOpen(false);
      return;
    }
    if (!findOpen || results.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHit((h) => Math.min(h + 1, results.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHit((h) => Math.max(h - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(results[hit]);
    }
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
  /** The same name on every board: a commander picks art like any line, and a
   *  card on Considering keeps the art it had in the deck. */
  const onEveryBoard = (apply: (prev: DeckCard[]) => DeckCard[]) => {
    setMain(apply);
    setCommanders(apply);
    setConsidering(apply);
  };
  const choosePrinting = (nm: string, p: Printing | null) =>
    onEveryBoard((prev) =>
      prev.map((d) =>
        d.name === nm
          ? p
            ? { ...d, set_code: p.set, collector_number: p.collector_number, image: p.image, image_small: p.image_small }
            : { name: d.name, count: d.count, tags: d.tags }
          : d,
      ),
    );

  const boardSetter = (board: Board) => (board === "deck" ? setMain : setConsidering);
  /** Remember a line about to leave its board, for Undo. */
  const rememberRemoval = (board: Board, nm: string) => {
    const lines = board === "deck" ? main : considering;
    const at = lines.findIndex((d) => d.name === nm);
    if (at >= 0) setRemoved({ line: lines[at], board, at });
  };
  const changeCount = (board: Board, nm: string, delta: number) => {
    if (((board === "deck" ? main : considering).find((d) => d.name === nm)?.count ?? 0) + delta <= 0) rememberRemoval(board, nm);
    boardSetter(board)((prev) => prev.flatMap((d) => (d.name === nm ? (d.count + delta <= 0 ? [] : [{ ...d, count: d.count + delta }]) : [d])));
  };
  const removeLine = (board: Board, nm: string) => boardSetter(board)((p) => p.filter((d) => d.name !== nm));
  /** Remove as the player asked for it: the line can come back with Undo.
   *  (`removeLine` alone is the half of a move, which has nothing to undo.) */
  const dropLine = (board: Board, nm: string) => {
    rememberRemoval(board, nm);
    removeLine(board, nm);
  };
  /** The removed line back where it was — count, printing, tags — or, if the
   *  name came back meanwhile, its copies added to that line. A card made
   *  commander since then has its copy in the command zone, which is one of
   *  the 100: that copy doesn't come back into the deck as well. */
  const undoRemoval = () => {
    if (!removed) return;
    const { board, at } = removed;
    const inCommand = board === "deck" && commanders.some((d) => d.name === removed.line.name);
    const line = inCommand ? { ...removed.line, count: removed.line.count - 1 } : removed.line;
    setRemoved(null);
    if (line.count <= 0) return;
    boardSetter(board)((p) =>
      p.some((d) => d.name === line.name)
        ? p.map((d) => (d.name === line.name ? { ...d, count: d.count + line.count } : d))
        : [...p.slice(0, at), line, ...p.slice(at)],
    );
  };
  /** Deck ↔ Considering, art, count and tags intact; a name already on the
   *  other board gains the copies. */
  const moveLine = (from: Board, nm: string) => {
    const line = (from === "deck" ? main : considering).find((d) => d.name === nm);
    if (!line) return;
    removeLine(from, nm);
    boardSetter(from === "deck" ? "considering" : "deck")((p) =>
      p.some((d) => d.name === nm) ? p.map((d) => (d.name === nm ? { ...d, count: d.count + line.count } : d)) : [...p, line],
    );
  };
  /** Tags go with the name, whichever boards it is on. */
  const setTags = (nm: string, tags: string[]) => onEveryBoard((prev) => prev.map((d) => (d.name === nm ? { ...d, tags } : d)));
  const addTag = (nm: string, raw: string, current: string[]) => {
    const tag = cleanTag(raw);
    if (tag && !current.includes(tag)) setTags(nm, [...current, tag]);
    setTagDraft("");
  };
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
    if (!cardInfo.has(into)) await learnAll([into]);
  };
  /** The command zone is one of the 100, not one more: a card promoted from
   *  the deck leaves the mainboard (one copy of it — a legendary already in
   *  the deck keeps its chosen art and tags), and the commander it replaces
   *  goes back into the deck rather than out of it. It used to stay in the
   *  mainboard as well, so the deck read 101 with the commander twice. */
  const setCommander = (c: Card) => {
    learn(c);
    if (commanders.some((d) => d.name === c.name)) return;
    const was = main.find((d) => d.name === c.name);
    const line = withArtFrom({ name: c.name, count: 1, ...(was?.tags?.length ? { tags: was.tags } : {}) }, was);
    setMain((prev) => [
      ...prev.flatMap((d) => (d.name === c.name ? (d.count <= 1 ? [] : [{ ...d, count: d.count - 1 }]) : [d])),
      ...commanders,
    ]);
    setCommanders([line]);
  };
  /** Back into the deck: "Remove as commander" is not "Remove from deck". */
  const unsetCommander = (nm: string) => {
    const cmd = commanders.find((d) => d.name === nm);
    if (!cmd) return;
    setCommanders((p) => p.filter((d) => d.name !== nm));
    setMain((p) => (p.some((d) => d.name === nm) ? p.map((d) => (d.name === nm ? { ...d, count: d.count + 1 } : d)) : [...p, cmd]));
  };

  // The text form of a line, Moxfield-style: printing, then tags.
  const lineText = (d: DeckCard) =>
    `${d.count} ${d.name}${d.set_code && d.collector_number ? ` (${d.set_code}) ${d.collector_number}` : ""}${(d.tags ?? []).map((t) => ` #${t}`).join("")}`;
  const openBulk = () =>
    setBulk({
      text: [
        ...main.map(lineText),
        ...(commanders.length ? ["", ...commanders.map(lineText)] : []),
        ...(considering.length ? ["", "Considering", ...considering.map(lineText)] : []),
      ].join("\n"),
      busy: false,
      unknown: [],
    });
  const applyBulk = async () => {
    if (!bulk) return;
    setBulk({ ...bulk, busy: true });
    try {
      const parsed = await parseDeckText(bulk.text);
      // Keep chosen art for lines the text didn't re-specify.
      const prevByName = new Map([...main, ...commanders, ...considering].map((d) => [d.name, d]));
      const merged = parsed.mainboard.map((d) => withArtFrom(d, prevByName.get(d.name)));
      const cmds = parsed.commanders.map((d) => withArtFrom(d, prevByName.get(d.name)));
      const cons = (parsed.considering ?? []).map((d) => withArtFrom(d, prevByName.get(d.name)));
      setMain(merged);
      setCommanders(cmds);
      setConsidering(cons);
      await learnAll([...merged, ...cmds, ...cons].map((c) => c.name));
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
  // The commanders' colour identity, for dimming search hits outside it;
  // null (no dimming) while any commander's card info is unknown.
  const deckIdentity = useMemo(() => {
    if (commanders.length === 0) return null;
    const s = new Set<string>();
    for (const dc of commanders) {
      const c = cardInfo.get(dc.name);
      if (!c) return null;
      for (const col of c.color_identity) s.add(col);
    }
    return s;
  }, [commanders, cardInfo]);
  /** Where a search hit already is, for its badge: singleton, so the most useful fact. */
  const haveIt = (nm: string) =>
    commanders.some((d) => d.name === nm) ? "commander"
    : main.some((d) => d.name === nm) ? "in deck"
    : considering.some((d) => d.name === nm) ? "considering"
    : null;
  // Mainboard cards outside the commanders' combined colour identity, badged
  // on tiles and lines. No commander, or one we know nothing about yet, badges
  // nothing; a card we know nothing about isn't badged either.
  const offColor = useMemo(() => {
    if (!deckIdentity) return new Set<string>();
    return new Set(main.filter((dc) => cardInfo.get(dc.name)?.color_identity?.some((c) => !deckIdentity.has(c))).map((dc) => dc.name));
  }, [main, deckIdentity, cardInfo]);
  // Every tag in use, for the filter row and the sheet's suggestions.
  const allTags = useMemo(() => {
    const s = new Set<string>();
    for (const c of [...main, ...commanders, ...considering]) for (const t of c.tags ?? []) s.add(t);
    return [...s].sort((a, b) => a.localeCompare(b));
  }, [main, commanders, considering]);
  const tagged = (lines: DeckCard[]) => (tagFilter ? lines.filter((d) => d.tags?.includes(tagFilter)) : lines);

  // Edited since the last save: the stored list (or plan) is no longer the open one.
  const unsavedList = savedList !== null && savedList !== listSignature(main, commanders, considering);
  const unsavedPlan = savedPlan !== null && savedPlan !== plan;
  const unsaved = unsavedList || unsavedPlan;
  // Work that leaving would lose: edits since the last save, or a new deck
  // with cards that was never saved. Save turns primary, and ← Decks and
  // closing the tab ask first.
  const dirty = !readOnly && (unsaved || (!savedId && total > 0));
  useEffect(() => {
    if (!dirty) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, [dirty]);
  const leave = () => {
    if (dirty && !window.confirm("Leave without saving? Your changes to this deck will be lost.")) return;
    onClose();
  };
  const persist = async (): Promise<string> => {
    setBusy(true);
    try {
      const saved = await saveDeck({ deck_id: savedId ?? undefined, name, mainboard: main, commanders, considering, gameplan: plan });
      setSavedId(saved.deck_id);
      setSavedList(listSignature(main, commanders, considering));
      setBracket(saved.validation?.bracket ?? null);
      setWarnings(saved.validation?.warnings ?? []);
      setUnsupported(new Set(saved.validation?.unsupported ?? []));
      setUnknownNames(new Set(saved.validation?.unresolved ?? []));
      setOrigin(saved.source ?? {});
      setPlan(saved.gameplan ?? "");
      setSavedPlan(saved.gameplan ?? "");
      setPlanHash(saved.gameplan_hash ?? "");
      setListHash(saved.list_hash ?? "");
      return saved.deck_id;
    } finally {
      setBusy(false);
    }
  };

  // The gameplan (docs/decks.md "Gameplan"). Generate writes the model's plan
  // for the *stored* list onto the deck — free when that list already has one
  // — and replaces what is there, so it asks first; the text is the player's
  // to edit from then on and saves with the deck. A plan saved unchanged over
  // an edited list keeps the list it was written for, which is what "stale"
  // reads off: the hashes differ and the text is as saved.
  const stale = !!plan && !unsavedPlan && !!planHash && !!listHash && planHash !== listHash;
  const generatePlan = async () => {
    if (!savedId) return;
    if (plan.trim() && !window.confirm("Replace this deck's gameplan with a generated one?")) return;
    setBusy(true);
    setPlanNote(null);
    try {
      const d = await generateGameplan(savedId);
      setPlan(d.gameplan);
      setSavedPlan(d.gameplan);
      setPlanHash(d.gameplan_hash);
      setListHash(d.list_hash);
      setPlanNote(d.cached ? "This list already had a plan — no model call." : "Written for this list. Edit anything; Save keeps it.");
    } catch (e) {
      setPlanNote(reason(e));
    } finally {
      setBusy(false);
    }
  };
  // A variant to play against: the same list, plan and Considering under a new
  // id, reopened here. Editing the copy is how "a version of your deck" is made.
  const duplicate = async () => {
    setBusy(true);
    setLoadError("");
    try {
      const saved = await saveDeck({ name: `${name} (copy)`, mainboard: main, commanders, considering, gameplan: plan });
      onClone(saved.deck_id);
    } catch (e) {
      setLoadError(String(e));
    } finally {
      setBusy(false);
    }
  };

  // The Moxfield link (docs/decks.md "The Moxfield link"): a deck can say where
  // its list is really kept, and this page links out to it. That is the whole
  // feature — nothing here, or anywhere, reads Moxfield (owner decision,
  // 2026-09-29). A list comes back by exporting it there and importing it here.
  const linkMox = async () => {
    if (!savedId) return;
    const url = window.prompt("Moxfield deck link (empty to unlink):", origin.moxfield ? MOXFIELD_DECK_URL + origin.moxfield : "");
    if (url === null) return;
    setBusy(true);
    try {
      const d = await linkMoxfield(savedId, url.trim());
      setOrigin(d.source ?? {});
      setLinkNote(d.source?.moxfield ? "Linked — this page now links out to it." : "Unlinked.");
    } catch (e) {
      setLinkNote(String(e));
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

  /** One board's lines as tiles or as lines; `board` says which sheet a tap opens. */
  const renderLines = (cards: DeckCard[], board: Board) =>
    view === "cards" ? (
      <div className="card-grid">
        {cards.map((dc) => (
          <div key={dc.name} className="card-tile" role="button" tabIndex={0} title={dc.name} {...peekProps(dc)} onClick={() => { unpeek(); setFocus({ name: dc.name, board }); }} onKeyDown={(e) => e.key === "Enter" && setFocus({ name: dc.name, board })}>
            <CardImage src={imageFor(dc)} name={dc.name} size="normal" />
            {dc.count > 1 && <span className="tile-badge">×{dc.count}</span>}
            {board === "deck" && unsupported.has(dc.name) && <span className="tile-badge tile-bad" title="Not in the game engine yet — the deck won't load with it">⚠ no engine</span>}
            {board === "deck" && unknownNames.has(dc.name) && <span className="tile-badge tile-bad" title="No card by this name — check the spelling; the game won't start with it">⚠ unknown card</span>}
            {board === "deck" && offColor.has(dc.name) && <span className="tile-badge tile-bad" title="Outside the commander's colors">⚠ off-color</span>}
            {dc.tags && dc.tags.length > 0 && <span className="tile-tags" title={dc.tags.join(", ")}>{dc.tags.join(" · ")}</span>}
            {dc.set_code && <span className="tile-set">{dc.set_code}</span>}
          </div>
        ))}
      </div>
    ) : (
      cards.map((dc) => (
        // A singleton that isn't a basic land rarely changes count: its −/+
        // show on hover or keyboard focus only ("quiet"), so the column reads clean.
        <div key={dc.name} className={`deck-line${dc.count > 1 || cardInfo.get(dc.name)?.type_line.startsWith("Basic") ? "" : " quiet"}`}>
          {!readOnly && <button className="step" onClick={() => changeCount(board, dc.name, -1)}>−</button>}
          <span className="line-count">{dc.count}</span>
          {!readOnly && <button className="step" onClick={() => changeCount(board, dc.name, +1)}>+</button>}
          <span className="line-name" title={cardInfo.get(dc.name)?.type_line}>
            {dc.name}
            {board === "deck" && unsupported.has(dc.name) && <span className="line-bad" title="Not in the game engine yet"> ⚠</span>}
            {board === "deck" && unknownNames.has(dc.name) && <span className="line-bad" title="No card by this name — check the spelling"> ⚠</span>}
            {board === "deck" && offColor.has(dc.name) && <span className="line-bad" title="Outside the commander's colors"> ⚠ off-color</span>}
            <TagChips tags={dc.tags} />
          </span>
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
      ))
    );

  return (
    <div className={`deckbuilder${readOnly ? " db-view" : ""}`}>
      <header className="db-header">
        <button className="link db-back" onClick={leave}>← Decks</button>
        {readOnly ? <span className="deck-name">{name}</span> : <input className="deck-name" value={name} onChange={(e) => setName(e.target.value)} />}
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
            <button className={`db-save${dirty ? " primary" : ""}`} disabled={busy} title={dirty ? "Unsaved changes" : undefined} onClick={persist}>
              {busy ? "Saving…" : "Save"}
            </button>
            <button className="primary db-play" disabled={busy || total === 0} onClick={async () => onPlay({ kind: "deck", deck_id: await persist(), name })}>
              Save &amp; Play
            </button>
          </>
        )}
      </header>

      {/* The summary strip (docs/decks.md "Deckbuilder UI"): the commander's
          tile — the only one it has — with what the deck adds up to. */}
      <section className="db-summary" aria-label="Deck summary">
        {commanders.length > 0 && (
          <div className="sum-thumbs">
            {commanders.map((dc) => (
              <div key={dc.name} className="card-tile sum-thumb" role="button" tabIndex={0} title={dc.name} {...peekProps(dc)} onClick={() => { unpeek(); setFocus({ name: dc.name, board: "deck" }); }} onKeyDown={(e) => e.key === "Enter" && setFocus({ name: dc.name, board: "deck" })}>
                <CardImage src={imageFor(dc)} name={dc.name} size="small" />
                <span className="tile-badge tile-cmd">★</span>
              </div>
            ))}
          </div>
        )}
        <div className="sum-text">
          <div className="sum-line">
            {commanders.length > 0 ? (
              <span className="sum-name" title={commanders.map((d) => d.name).join(" + ")}>{commanders.map((d) => d.name).join(" + ")}</span>
            ) : (
              <span className="muted sum-name sum-none">{readOnly ? "No commander" : "No commander — tap ★ on a legendary creature"}</span>
            )}
            <div className="colors">
              {Object.entries(colorCounts).map(([c, n]) => (
                <span key={c} className="pip" style={{ background: PIP[c] ?? "#ccc" }}>{n}</span>
              ))}
            </div>
          </div>
          <div className="sum-line">
            <span className="count-pill">
              {total} cards
              {bracket && (
                <span className="bracket-pill" title={bracket.reasons.join("; ")}>
                  {" "}· bracket {bracket.bracket} ({bracket.label}) · {bracket.game_changers.length} GC
                </span>
              )}
            </span>
            {warnings.length > 0 && (
              <button ref={warnBtnRef} className="link deck-warnings" aria-expanded={warnOpen} aria-controls="db-warn-list" onClick={() => setWarnOpen((o) => !o)}>
                ⚠ {warnings.length === 1 ? warnings[0] : `${warnings.length} issues`}
              </button>
            )}
          </div>
        </div>
        {curve.known > 0 && (
          <div className="curve" title={`Nonland cards by mana value · avg ${(curve.buckets.reduce((s, n, i) => s + n * i, 0) / curve.known).toFixed(2)} · ${curve.known} nonland`}>
            {curve.buckets.map((n, i) => (
              <div key={i} className="curve-col">
                <div className="curve-n">{n || ""}</div>
                <div className="curve-bar" style={{ height: `${Math.round((n / curve.max) * 22)}px` }} />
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
        {readOnly && note && <span className="muted db-note sum-extra" title={note}>{note}</span>}
        {flashNote && <span className="db-flash sum-extra" role="status">{flashNote}</span>}
        {loadError && <span className="db-error sum-extra" title={loadError}>⚠ Couldn't load this deck — it may have been deleted.</span>}
      </section>
      {warnOpen && warnings.length > 0 && (
        <div className="db-warn-list" id="db-warn-list" ref={warnRef} role="region" aria-label="Deck issues">
          <ul>
            {warnings.map((w, i) => <li key={i}>{w}</li>)}
          </ul>
        </div>
      )}

      <div className="db-body">
        <section className="db-list">
          {!readOnly && (
            <div className="db-find" ref={findRef}>
              <input
                autoFocus={window.matchMedia("(min-width: 761px)").matches}
                placeholder="Search cards… (↵ adds the first hit)"
                value={query}
                onChange={(e) => { setQuery(e.target.value); setFindOpen(true); }}
                onFocus={() => setFindOpen(true)}
                onKeyDown={onFindKey}
                aria-label="Search cards"
              />
              {findOpen && query.trim() !== "" && (
                <div className="db-find-pop" role="listbox">
                  {results.map((c, i) => {
                    const have = haveIt(c.name);
                    const offColor = deckIdentity !== null && c.color_identity.some((col) => !deckIdentity.has(col));
                    return (
                    <div
                      key={c.oracle_id}
                      role="option"
                      aria-selected={i === hit}
                      className={`find-hit ${i === hit ? "on" : ""} ${offColor ? "off-color" : ""}`}
                      title={offColor ? "outside the commander's colors" : undefined}
                      onMouseEnter={() => setHit(i)}
                      onClick={() => pick(c)}
                    >
                      <CardImage src={c.image_small} name={c.name} size="small" />
                      <span className="find-name">
                        {c.name} <span className="muted"><ManaText text={c.mana_cost} /></span>
                        <div className="find-type">{c.type_line}</div>
                      </span>
                      {have && <span className="find-have">{have}</span>}
                      {c.type_line.includes("Legendary") && c.type_line.includes("Creature") && (
                        <button className="find-cmd" title="Make this the commander" onClick={(e) => { e.stopPropagation(); setCommander(c); setQuery(""); setFindOpen(false); }}>★</button>
                      )}
                    </div>
                    );
                  })}
                  {results.length === 0 && debounced.trim() !== "" && !searching && <div className="find-none">No card matches.</div>}

                </div>
              )}
            </div>
          )}
          <div className="db-toolbar">
            <div className="db-view">
              <button className={view === "cards" ? "on" : ""} onClick={() => switchView("cards")}>Cards</button>
              <button className={view === "list" ? "on" : ""} onClick={() => switchView("list")}>List</button>
              {llm && (
                <button
                  className={view === "plan" ? "on" : ""}
                  title="The plan an AI pilot follows when it plays this deck as an opponent"
                  onClick={() => switchView("plan")}
                >
                  Gameplan{plan.trim() ? " ·" : ""}
                </button>
              )}
            </div>
            {view !== "plan" && (
              <div className="db-sort" role="group" aria-label="Sort within a group">
                Sort:
                <button className={`link ${sort === "mv" ? "on" : ""}`} aria-pressed={sort === "mv"} onClick={() => switchSort("mv")}>mana value</button>
                |
                <button className={`link ${sort === "name" ? "on" : ""}`} aria-pressed={sort === "name"} onClick={() => switchSort("name")}>name</button>
              </div>
            )}
            {/* On a phone the links below fold into one ⋯ menu: a plain list
                under the button, closed by any pick, a click outside or Esc. */}
            {!readOnly && phone && (
              <div className="db-more">
                {linkNote && <span className="db-sync-note" title={linkNote}>{linkNote}</span>}
                <button className="link db-more-btn" aria-label="More deck actions" aria-expanded={moreOpen} onClick={() => setMoreOpen((o) => !o)}>⋯</button>
              </div>
            )}
            {!readOnly && (!phone || moreOpen) && (
              <div className={phone ? "db-tools db-more-menu" : "db-tools"} onClick={phone ? () => setMoreOpen(false) : undefined}>
                <button className="link" onClick={openBulk} title="Edit the whole list as text, Moxfield-style">✎ Edit as text</button>
                {llm && (
                <button
                  className="link db-strengthen"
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
                )}
                {origin.moxfield ? (
                  <>
                    <a href={MOXFIELD_DECK_URL + origin.moxfield} target="_blank" rel="noreferrer" title="Open this deck on Moxfield">Moxfield ↗</a>
                    <button className="link" disabled={busy} title="Forget the link (the list stays exactly as it is)" onClick={linkMox}>Unlink</button>
                  </>
                ) : (
                  <button
                    className="link"
                    disabled={busy || !savedId}
                    title={savedId ? "Remember where this list is kept, as a link from this page" : "Save the deck first"}
                    onClick={linkMox}
                  >
                    Link Moxfield
                  </button>
                )}
                {linkNote && !phone && <span className="db-sync-note" title={linkNote}>{linkNote}</span>}
                {savedId && (
                  <button className="link" disabled={busy} title="A copy of this deck — list, plan and Considering — to change into a variant" onClick={duplicate}>
                    Duplicate
                  </button>
                )}
                {savedId && (
                  <button
                    className="link x db-delete"
                    disabled={busy}
                    title="Delete this deck"
                    onClick={async () => {
                      if (!window.confirm(`Delete "${name}"? This can't be undone.`)) return;
                      setBusy(true);
                      try {
                        await deleteDeck(savedId);
                        onClose();
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    Delete deck
                  </button>
                )}
              </div>
            )}
          </div>
          {view === "plan" && (
            <div className="db-plan">
              <p className="muted db-plan-hint">
                {readOnly
                  ? plan
                    ? "The plan this deck's pilot follows — reviewed by a person against this exact list. Clone the deck to make it yours and change it."
                    : "This deck carries no plan of its own; a pilot given it gets a generated one."
                  : "What an AI pilot follows when it plays this deck as an opponent: yours to write, or generate one and edit it. It saves with the deck and goes with it into a game. Empty means the pilot gets a generated plan."}
              </p>
              {!readOnly && (
                <div className="db-plan-tools">
                  <button
                    className="link"
                    disabled={busy || !savedId || unsavedList}
                    title={
                      !savedId
                        ? "Save the deck first"
                        : unsavedList
                          ? "Save your card changes first — the plan is written for the deck as it is stored"
                          : "Write the model's plan for this list onto the deck (one model call for a list that has none; free when it already has one)"
                    }
                    onClick={generatePlan}
                  >
                    ✦ Generate
                  </button>
                  {!plan.trim() && <button className="link" onClick={() => setPlan(PLAN_TEMPLATE)}>Start from the headings</button>}
                  {plan.trim() && <button className="link" disabled={busy} title="No plan of its own: the pilot gets a generated one" onClick={() => setPlan("")}>Clear</button>}
                  {stale && (
                    <span className="db-plan-stale" title="The cards changed since this plan was written or generated. The pilot follows it as written; Generate writes one for the list as it stands.">
                      ⚠ Written for an earlier version of this list
                    </span>
                  )}
                  {planNote && <span className="db-sync-note" title={planNote}>{planNote}</span>}
                </div>
              )}
              <textarea
                className="plan-text"
                value={plan}
                readOnly={readOnly}
                onChange={(e) => setPlan(e.target.value)}
                placeholder={readOnly ? "" : PLAN_TEMPLATE + "\nWhat the deck is for, how it wins, what to keep, what to tutor for, what never to do — in your words. Name the cards."}
                aria-label="Gameplan"
                spellCheck
              />
              <div className="muted db-plan-meta">
                {plan.trim() ? `${plan.trim().split(/\s+/).length} words` : "No plan yet"}
                {!readOnly && unsavedPlan ? " · unsaved" : ""}
              </div>
            </div>
          )}
          {view !== "plan" && (
            <>
              {allTags.length > 0 && (
                <div className="tag-filter">
                  <span>Tags:</span>
                  {allTags.map((t) => (
                    <button key={t} className={`tag-chip ${tagFilter === t ? "on" : ""}`} onClick={() => setTagFilter(tagFilter === t ? null : t)}>{t}</button>
                  ))}
                  {tagFilter && <button className="link" onClick={() => setTagFilter(null)}>show all</button>}
                </div>
              )}
              {/* The groups: in list view on a wide screen, newspaper columns. */}
              <div className={`db-groups${view === "list" ? " db-groups-list" : ""}`}>
          {groupByType(cardInfo, tagged(main), sort).map(([type, cards]) => (
            <div key={type} className="type-group">
              <h3>{type} ({cards.reduce((s, d) => s + d.count, 0)})</h3>
              {renderLines(cards, "deck")}
            </div>
          ))}
          {considering.length > 0 && (
            <div className="type-group considering">
              <h3 title="Cards you're thinking about — not part of the deck">Considering ({tagged(considering).reduce((s, d) => s + d.count, 0)})</h3>
              {renderLines(tagged(considering), "considering")}
            </div>
          )}
              </div>
          {total === 0 && !readOnly && <p className="muted">Search above and add cards to build your deck — or ✎ Edit as text and paste a list.</p>}
          {total === 0 && readOnly && !loadError && <p className="muted">Loading the list…</p>}
          {total === 0 && loadError && <p className="db-error">{loadError}</p>}
            </>
          )}
        </section>
      </div>

      {removed && !readOnly && (
        <div className="db-undo" role="status">
          <span>Removed {removed.line.name}</span>
          <span className="muted"> · </span>
          <button className="link" onClick={undoRemoval}>Undo</button>
        </div>
      )}

      {peek && !focus && (
        <div className="db-peek" role="tooltip" aria-label={peek.name} style={{ left: peek.left, top: peek.top }}>
          <CardImage src={peek.src} name={peek.name} size="large" />
        </div>
      )}

      {focus && (() => {
        // The line on the board that was tapped (count, remove, move) and/or
        // the commander line; either carries art. Tags go with the name.
        const onDeck = focus.board === "deck";
        const line = (onDeck ? main : considering).find((d) => d.name === focus.name);
        const cmd = onDeck ? commanders.find((d) => d.name === focus.name) : undefined;
        const dc = line ?? cmd;
        const info = cardInfo.get(focus.name);
        const isCmd = !!cmd;
        const tags = dc?.tags ?? [];
        const close = () => { setFocus(null); setTagDraft(""); };
        return (
          <div className="sheet-backdrop" onClick={close}>
            <div className="sheet deck-card-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={focus.name}>
              <div className="sheet-grip" />
              <div className="sheet-body">
                <CardImage src={dc?.image ?? info?.image} name={focus.name} size="large" />
                <div className="sheet-text">
                  <div className="sheet-title">
                    <span className="sheet-name">{focus.name}</span>
                    <span className="sheet-cost"><ManaText text={info?.mana_cost ?? ""} /></span>
                  </div>
                  <div className="muted sheet-type">{info?.type_line ?? ""}{!onDeck && " · considering"}</div>
                  {/* A view's card sheet is the card reader only: count, art and
                      commander controls belong to a deck you own. */}
                  {dc && !readOnly && (
                    <div className="tile-actions">
                      {line && (
                        <>
                          <button className="step" onClick={() => changeCount(focus.board, line.name, -1)}>−</button>
                          <span className="line-count">{line.count}</span>
                          <button className="step" onClick={() => changeCount(focus.board, line.name, +1)}>+</button>
                        </>
                      )}
                      <button onClick={() => { close(); openPrintings(dc.name); }}>{dc.set_code ? `Art: ${dc.set_code} ${dc.collector_number}` : "Choose art"}</button>
                    </div>
                  )}
                  {readOnly && line && line.count > 1 && <div className="muted">×{line.count} in the deck</div>}
                  {dc && !readOnly && (
                    <div className="tag-row" title="Your own notes on this card — ramp, wincon, cut? — kept with the deck">
                      {tags.map((t) => (
                        <span key={t} className="tag-chip">
                          {t}
                          <button className="link x" aria-label={`Remove tag ${t}`} onClick={() => setTags(dc.name, tags.filter((x) => x !== t))}>×</button>
                        </span>
                      ))}
                      <input
                        className="tag-input"
                        list="deck-tags"
                        placeholder={tags.length ? "+ tag" : "+ tag (ramp, wincon…)"}
                        value={tagDraft}
                        onChange={(e) => setTagDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === ",") {
                            e.preventDefault();
                            addTag(dc.name, tagDraft, tags);
                          }
                        }}
                        onBlur={() => tagDraft.trim() && addTag(dc.name, tagDraft, tags)}
                      />
                      <datalist id="deck-tags">
                        {allTags.filter((t) => !tags.includes(t)).map((t) => <option key={t} value={t} />)}
                      </datalist>
                    </div>
                  )}
                  {!readOnly && (
                    <div className="tile-actions">
                      {onDeck && info?.type_line.includes("Legendary") && !isCmd && (
                        <button onClick={() => { setCommander(info); close(); }}>★ Make commander</button>
                      )}
                      {isCmd && <button onClick={() => { unsetCommander(focus.name); close(); }}>Remove as commander</button>}
                      {line && onDeck && <button title="Out of the deck, onto the Considering list" onClick={() => { moveLine("deck", line.name); close(); }}>⇄ Considering</button>}
                      {line && !onDeck && <button title="Into the deck" onClick={() => { moveLine("considering", line.name); close(); }}>⇄ Into the deck</button>}
                      {line && <button className="x" onClick={() => { dropLine(focus.board, line.name); close(); }}>{onDeck ? "Remove from deck" : "Remove"}</button>}
                    </div>
                  )}
                  <div className="sheet-rules">
                    {(info?.oracle_text ?? "").split("\n").filter(Boolean).map((line, i) => (
                      <p key={i}><ManaText text={line} /></p>
                    ))}
                  </div>
                </div>
              </div>
              <button className="sheet-close" onClick={close}>Close</button>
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
              <span className="muted">one card per line · the commander last (a blank line before it is optional) · a Considering section · #tags</span>
            </div>
            <textarea
              className="bulk-text"
              value={bulk.text}
              onChange={(e) => setBulk({ ...bulk, text: e.target.value })}
              spellCheck={false}
              placeholder={"1 Baleful Strix #removal\n1 Sol Ring (CMM) 391 #ramp\n…\n\n1 Your Commander\n\nConsidering\n1 A card you're thinking about"}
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
                const current = [...main, ...commanders, ...considering].find((d) => d.name === picking.name);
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
