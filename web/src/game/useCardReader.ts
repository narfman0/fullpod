// Reading cards: the printed-card cache (image + oracle text, fetched lazily
// for whatever is on the board and stack), the chosen printings, token art
// (`docs/decks.md` "Token art" — a token has no card-index row, so it resolves by
// signature instead), the board lookups the badges use, and the three ways
// to read a card — hover peek, hold / right-click sheet, log mention
// (docs/board-ui.md "Card reader").
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getCardByName, getDeck, getMe, getTokenArt, setDeckTokenArt as apiSetDeckTokenArt, setMyTokenArt as apiSetMyTokenArt } from "../api";
import { type CardLookups, commanderCards, faces } from "../Board";
import { usePeek } from "../CardPeek";
import { printedName } from "../faceDown";
import type { MentionContext } from "../LogText";
import type { BoardCard, BoardPlayer, Card, StackItem, TokenArt, TokenArtChoice } from "../types";
import type { DeckLine } from "./restOfDeck";

/** Every card a player's zones show (the ones a reader can be opened on),
 *  the revealed library top included: a play from it ("Forest (land · from
 *  library)") is an option whose card is not on the board, and this is what
 *  lets it open the live card by id rather than the printed one by name. */
function playerCards(p: BoardPlayer): BoardCard[] {
  return [...commanderCards(p), ...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? []), ...(p.top_card ? [p.top_card] : [])];
}

/** A fetch-cache key for a token's signature inputs — not the server's own
 *  `signature` string (that comes back in the response and is what overrides
 *  are keyed by), just enough to dedupe requests for the same token. */
function tokenKey(card: BoardCard): string {
  const [power, toughness] = artPT(card);
  return `${card.name}\u0000${power ?? ""}\u0000${toughness ?? ""}`;
}

/** The power/toughness a token's art is keyed by: the *printed* pair, which
 *  the board sends as `base_power`/`base_toughness` — the token as created
 *  (engine ≥ pin/2026-09-19b). A Beast under an anthem is 4/4 on the board
 *  but still asks for the 3/3 print. An older seat and a non-creature token
 *  (Clue, Treasure) send neither; the current pair stands in, as it did. */
function artPT(card: BoardCard): [string | undefined, string | undefined] {
  return [card.base_power ?? card.power, card.base_toughness ?? card.toughness];
}

export function useCardReader({ board, stackItems, deckId }: { board: BoardPlayer[] | null; stackItems: StackItem[]; deckId?: string }) {
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  const [sheet, setSheet] = useState<BoardCard | null>(null);
  // Names the card index answered 404 for (a token like "Treasure Token",
  // a log span that isn't a card): asked once, never again. The effect below
  // re-runs whenever `cards` changes, so a miss it didn't remember was asked
  // again on every render, a request loop for as long as the name stayed up.
  const missesRef = useRef(new Set<string>());
  // Lookups on their way, by name, so a name is asked for once however many
  // boards arrive before the answer. Joining a game replays its whole record,
  // hundreds of boards in a few seconds: each used to ask again for every
  // name still unanswered and drop the answers a later board had overtaken,
  // thousands of requests, more than the browser will hold at once.
  const askingRef = useRef(new Map<string, Promise<Card | null>>());
  // Only a 404 is a miss. A lookup that failed any other way (the browser
  // refusing it, the network) says nothing about the name, and remembering it
  // left a real card with no image or text for the rest of the game; it is
  // asked for again when the board next changes.
  const ask = useCallback((name: string): Promise<Card | null> => {
    const asking = askingRef.current.get(name);
    if (asking) return asking;
    const lookup = getCardByName(name)
      .then((c): Card | null => c)
      .catch((e: unknown) => {
        if (e instanceof Error && e.message.startsWith("404")) missesRef.current.add(name);
        return null;
      })
      .finally(() => askingRef.current.delete(name));
    askingRef.current.set(name, lookup);
    return lookup;
  }, []);

  // Lazily fetch card data (image + oracle text) for names on the board and stack.
  // An answer is kept whichever board asked for it: the card is the same card.
  useEffect(() => {
    if (!board) return;
    const names = new Set<string>();
    // A face-down card of yours is fetched by the card it is (#83).
    for (const p of board) for (const c of faces(p)) names.add(printedName(c));
    for (const item of stackItems) names.add(item.source_card ?? item.name);
    const missing = [...names].filter((n) => !cards.has(n) && !missesRef.current.has(n) && !askingRef.current.has(n));
    if (!missing.length) return;
    void Promise.all(missing.map((n) => ask(n).then((c) => [n, c] as const))).then((pairs) => {
      setCards((prev) => {
        if (pairs.every(([n, c]) => !c || prev.has(n))) return prev;
        const next = new Map(prev);
        for (const [n, c] of pairs) if (c) next.set(n, c);
        return next;
      });
    });
  }, [board, cards, ask]);

  // Your deck's chosen printings (Moxfield-style) win over the default art —
  // on your cards. An opponent's copy of a card you run shows the default:
  // the lookup takes the owner, and only yours (or an unattributed name, as
  // in a motion ghost) gets the chosen printing. The deck record also carries
  // this deck's token-art overrides (`docs/decks.md` "Token art").
  const [chosenArt, setChosenArt] = useState<Map<string, string>>(new Map());
  const [deckTokenArt, setDeckTokenArtMap] = useState<Map<string, TokenArtChoice>>(new Map());
  // The decklist itself: a search of a zone the board can't see subtracts
  // everything visible from it to show the rest of the deck
  // (`game/restOfDeck.ts`).
  const [deckCards, setDeckCards] = useState<DeckLine[]>([]);
  const refreshDeck = useCallback(() => {
    if (!deckId) return;
    getDeck(deckId)
      .then((d) => {
        setChosenArt(new Map([...d.mainboard, ...d.commanders].filter((c) => c.image).map((c) => [c.name, c.image as string])));
        setDeckTokenArtMap(new Map(Object.entries(d.token_art ?? {})));
        setDeckCards(d.mainboard.map((c) => ({ name: c.name, count: c.count })));
      })
      .catch(() => {});
  }, [deckId]);
  useEffect(refreshDeck, [refreshDeck]);

  // Your account's standing token-art preference, across every deck/game —
  // a "how I like my tokens to look" setting, so (unlike chosen printings)
  // it applies to every token you see, not just your own permanents.
  const [myTokenArt, setMyTokenArtMap] = useState<Map<string, TokenArtChoice>>(new Map());
  const refreshMe = useCallback(() => {
    getMe()
      .then((me) => setMyTokenArtMap(new Map(Object.entries(me?.token_art ?? {}))))
      .catch(() => {});
  }, []);
  useEffect(refreshMe, [refreshMe]);

  // Lazily fetch each distinct token's art (system default + every print) by
  // signature — a token has no card-index row (`docs/decks.md` "Token art").
  const [tokenArt, setTokenArt] = useState<Map<string, TokenArt>>(new Map());
  useEffect(() => {
    if (!board) return;
    const wanted = new Map<string, BoardCard>();
    for (const p of board) for (const c of faces(p)) if (c.token) wanted.set(tokenKey(c), c);
    const missing = [...wanted.entries()].filter(([k]) => !tokenArt.has(k));
    if (!missing.length) return;
    let live = true;
    Promise.all(
      missing.map(([k, c]) => getTokenArt(c.name, ...artPT(c)).then((t) => [k, t] as const).catch(() => [k, undefined] as const)),
    ).then((pairs) => {
      if (!live) return;
      setTokenArt((prev) => {
        const next = new Map(prev);
        for (const [k, t] of pairs) if (t) next.set(k, t);
        return next;
      });
    });
    return () => {
      live = false;
    };
  }, [board, tokenArt]);

  const youName = board?.find((p) => p.is_you)?.name;
  const imageFor = useCallback(
    (card: BoardCard, owner?: string) => {
      const mine = owner === undefined || owner === youName;
      if (card.token) {
        const entry = tokenArt.get(tokenKey(card));
        if (!entry) return undefined;
        const choice = (mine ? deckTokenArt.get(entry.signature) : undefined) ?? myTokenArt.get(entry.signature);
        return choice?.image ?? entry.default?.image ?? undefined;
      }
      return (mine ? chosenArt.get(card.name) : undefined) ?? cards.get(card.name)?.image;
    },
    [cards, chosenArt, youName, tokenArt, deckTokenArt, myTokenArt],
  );

  /** This token's art, ready for the sheet's picker: its signature + every
   *  print, and the deck/player override currently in effect (if any). */
  const tokenArtFor = useCallback(
    (card: BoardCard) => {
      const entry = tokenArt.get(tokenKey(card));
      if (!entry) return undefined;
      return { art: entry, deckChoice: deckTokenArt.get(entry.signature), myChoice: myTokenArt.get(entry.signature) };
    },
    [tokenArt, deckTokenArt, myTokenArt],
  );

  /** Set (or clear, with `choice: null`) a token-art override; refreshes the
   *  board's copy of whichever scope changed. */
  const setTokenArtOverride = useCallback(
    async (signature: string, choice: TokenArtChoice | null, scope: "deck" | "me") => {
      if (scope === "deck") {
        if (!deckId) return;
        await apiSetDeckTokenArt(deckId, signature, choice);
        refreshDeck();
      } else {
        await apiSetMyTokenArt(signature, choice);
        refreshMe();
      }
    },
    [deckId, refreshDeck, refreshMe],
  );

  // Whose card this is, for the image lookup: the board's `owner` field (a
  // stolen permanent), else the player whose zone holds it. A card with no
  // board home — a printed name from the log, a stack item's source — is
  // unattributed, which `imageFor` reads as yours.
  const ownerOf = useCallback(
    (card: BoardCard) => {
      if (card.owner) return card.owner;
      if (!card.id) return undefined;
      for (const p of board ?? []) for (const c of playerCards(p)) if (c.id === card.id) return p.name;
      return undefined;
    },
    [board],
  );
  /** The image the reader shows for this card — the same one the board
   *  lifts, chosen printing included (the sheet and the hover peek used to
   *  read the card cache's default art; `docs/decks.md` "Printings"). A
   *  face-down card of yours shows the card it is, which the board tile
   *  doesn't (`printed_name`, #83). */
  const imageOf = useCallback(
    (card: BoardCard) => imageFor(card.printed_name ? { ...card, name: card.printed_name } : card, ownerOf(card)),
    [imageFor, ownerOf],
  );

  // ---- board legibility wiring ----
  // Board cards by engine short id (attachment names) and by log uid (log mentions).
  const byId = useMemo(() => {
    const m = new Map<string, BoardCard>();
    for (const p of board ?? []) for (const c of playerCards(p)) if (c.id) m.set(c.id, c);
    return m;
  }, [board]);
  const byUid = useCallback(
    (uid: string) => {
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.uid === uid) return c;
      return undefined;
    },
    [board],
  );
  const lookups = useMemo<CardLookups>(
    () => ({ oracle: (name) => cards.get(name)?.oracle_text, byId: (id) => byId.get(id) }),
    [cards, byId],
  );
  // Exact-name fetch for log mentions, remembering misses in the same set
  // (candidate spans include non-card words, so 404s are normal and
  // shouldn't repeat).
  const ensureCard = useCallback(
    async (name: string): Promise<Card | null> => {
      const hit = cards.get(name);
      if (hit) return hit;
      if (missesRef.current.has(name)) return null;
      const c = await ask(name);
      if (c) setCards((prev) => (prev.has(name) ? prev : new Map(prev).set(name, c)));
      return c;
    },
    [cards, ask],
  );
  // Reading a card: hover peeks (desktop), hold / right-click opens the sheet.
  // The sheet replaces any peek, and nothing peeks while a sheet is up (its
  // backdrop takes the pointer).
  const { peek, bind: peekFor, close: closePeek } = usePeek(ensureCard);
  // The sheet reads the card index for any card the board sends without
  // `rules` (#78: printed text stays out of the stream), so opening it
  // fetches a name nothing prefetched — a graveyard card under the top one,
  // a revealed or looked-at card.
  const openSheet = useCallback(
    (c: BoardCard) => {
      closePeek();
      setSheet(c);
      void ensureCard(printedName(c));
    },
    [closePeek, ensureCard],
  );
  // Hovering/holding a log mention glows the matching board permanent.
  const [mentionUid, setMentionUid] = useState<string | null>(null);
  const highlight = useMemo(() => {
    const c = mentionUid ? byUid(mentionUid) : undefined;
    return c?.id ? new Set([c.id]) : new Set<string>();
  }, [mentionUid, byUid]);
  const mentionCtx = useMemo<MentionContext>(
    () => ({
      card: (name) => cards.get(name),
      ensure: ensureCard,
      byUid,
      open: openSheet,
      highlight: setMentionUid,
      peek: peekFor,
    }),
    [cards, ensureCard, byUid, openSheet, peekFor],
  );
  // Inspecting a stack item: prefer the live board card for the source (so
  // granted abilities show); fall back to the printed card by name.
  const inspectStack = useCallback(
    (item: StackItem) => {
      const name = item.source_card ?? item.name;
      for (const p of board ?? []) for (const c of p.battlefield ?? []) if (c.name === name) return openSheet(c);
      openSheet({ name });
    },
    [board, openSheet],
  );

  return {
    cards,
    deckCards,
    imageFor,
    imageOf,
    byId,
    lookups,
    peek,
    peekFor,
    closePeek,
    sheet,
    setSheet,
    openSheet,
    highlight,
    mentionCtx,
    inspectStack,
    tokenArtFor,
    setTokenArtOverride,
    canSetDeckArt: !!deckId,
  };
}
