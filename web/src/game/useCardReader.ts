// Reading cards: the printed-card cache (image + oracle text, fetched lazily
// for whatever is on the board and stack), the chosen printings, the board
// lookups the badges use, and the three ways to read a card — hover peek,
// hold / right-click sheet, log mention (docs/board-ui.md "Card reader").
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getCardByName, getDeck } from "../api";
import { type CardLookups, commanderCards, faces } from "../Board";
import { usePeek } from "../CardPeek";
import type { MentionContext } from "../LogText";
import type { BoardCard, BoardPlayer, Card, StackItem } from "../types";

export function useCardReader({ board, stackItems, deckId }: { board: BoardPlayer[] | null; stackItems: StackItem[]; deckId?: string }) {
  const [cards, setCards] = useState<Map<string, Card>>(new Map());
  const [sheet, setSheet] = useState<BoardCard | null>(null);

  // Lazily fetch card data (image + oracle text) for names on the board and stack.
  useEffect(() => {
    if (!board) return;
    const names = new Set<string>();
    for (const p of board) for (const c of faces(p)) names.add(c.name);
    for (const item of stackItems) names.add(item.source_card ?? item.name);
    const missing = [...names].filter((n) => !cards.has(n));
    if (!missing.length) return;
    let live = true;
    Promise.all(missing.map((n) => getCardByName(n).then((c) => [n, c] as const).catch(() => [n, undefined] as const))).then(
      (pairs) => {
        if (!live) return;
        setCards((prev) => {
          const next = new Map(prev);
          for (const [n, c] of pairs) if (c) next.set(n, c);
          return next;
        });
      },
    );
    return () => {
      live = false;
    };
  }, [board, cards]);

  // Your deck's chosen printings (Moxfield-style) win over the default art —
  // on your cards. An opponent's copy of a card you run shows the default:
  // the lookup takes the owner, and only yours (or an unattributed name, as
  // in a motion ghost) gets the chosen printing.
  const [chosenArt, setChosenArt] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    if (!deckId) return;
    getDeck(deckId)
      .then((d) => setChosenArt(new Map(d.mainboard.filter((c) => c.image).map((c) => [c.name, c.image as string]))))
      .catch(() => {});
  }, [deckId]);
  const youName = board?.find((p) => p.is_you)?.name;
  const imageFor = useCallback(
    (name: string, owner?: string) => (owner === undefined || owner === youName ? chosenArt.get(name) : undefined) ?? cards.get(name)?.image,
    [cards, chosenArt, youName],
  );

  // ---- board legibility wiring ----
  // Board cards by engine short id (attachment names) and by log uid (log mentions).
  const byId = useMemo(() => {
    const m = new Map<string, BoardCard>();
    for (const p of board ?? [])
      for (const c of [...commanderCards(p), ...(p.hand ?? []), ...(p.battlefield ?? []), ...(p.graveyard ?? []), ...(p.exile ?? [])])
        if (c.id) m.set(c.id, c);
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
  // Exact-name fetch for log mentions, remembering misses (candidate spans
  // include non-card words, so 404s are normal and shouldn't repeat).
  const missesRef = useRef(new Set<string>());
  const ensureCard = useCallback(
    async (name: string): Promise<Card | null> => {
      const hit = cards.get(name);
      if (hit) return hit;
      if (missesRef.current.has(name)) return null;
      try {
        const c = await getCardByName(name);
        setCards((prev) => new Map(prev).set(name, c));
        return c;
      } catch {
        missesRef.current.add(name);
        return null;
      }
    },
    [cards],
  );
  // Reading a card: hover peeks (desktop), hold / right-click opens the sheet.
  // The sheet replaces any peek, and nothing peeks while a sheet is up (its
  // backdrop takes the pointer).
  const { peek, bind: peekFor, close: closePeek } = usePeek(ensureCard);
  const openSheet = useCallback(
    (c: BoardCard) => {
      closePeek();
      setSheet(c);
    },
    [closePeek],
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

  return { cards, imageFor, byId, lookups, peek, peekFor, closePeek, sheet, setSheet, openSheet, highlight, mentionCtx, inspectStack };
}
