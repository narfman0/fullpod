// The pending decision wired to the board: which cards and players are
// controls right now, the combat multi-select, what a tap means, and the
// marks the board draws. Every option comes from the engine's enumerated
// list; the client never decides legality (docs/board-ui.md "Decisions").
import { useCallback, useEffect, useMemo, useState } from "react";
import { type CardMarks, NO_MARKS } from "../Board";
import { keywordsIn } from "../keywords";
import type { BoardCard, BoardPlayer, Card, DecisionKind, DecisionOption, DecisionRequest } from "../types";

// Kinds where the board itself is the control; everything else is buttons.
const ON_BOARD = new Set(["priority", "attackers", "blockers", "target", "mana"]);

export interface DecisionControls {
  kind: DecisionKind;
  /** The board is the control (tap cards / players); false = a button panel. */
  onBoard: boolean;
  /** Options whose card is visible on the board, by card id. */
  refMap: Map<string, DecisionOption>;
  /** Cards offered only as mana sources (tappable, never lit). */
  manaIds: Set<string>;
  /** How many on-board options are something to play (not mana). */
  playable: number;
  playerTargets: Map<string, DecisionOption>;
  incoming: Set<string>;
  passOption?: DecisionOption;
  allOption?: DecisionOption;
  /** Options with no card on the board to tap (players are handled separately). */
  looseOptions: DecisionOption[];
  notTargetable: { card: BoardCard; reason: string }[];
  /** Names the pending prompt may mention as plain text: NamedText links exactly these. */
  knownNames: Set<string>;
  /** Option -> the live permanent to open (granted abilities, counters), if it is on the board. */
  cardForOption: (o: DecisionOption) => BoardCard | undefined;
  answer: (choice: string) => void;
  onTap: (card: BoardCard) => void;
  marks: CardMarks;
  selected: Set<string>;
  blocks: Map<string, string>;
  pendingBlocker: string | null;
  clearSelection: () => void;
}

export function useDecision({
  pending,
  board,
  display,
  cards,
  byId,
  highlight,
  sendDecision,
}: {
  pending: DecisionRequest | null;
  board: BoardPlayer[] | null;
  /** Engine usernames -> display names (game.created). */
  display: Record<string, string>;
  cards: Map<string, Card>;
  byId: Map<string, BoardCard>;
  /** Board ids glowing for a hovered log mention (useCardReader). */
  highlight: Set<string>;
  sendDecision: (requestId: string, choice: string) => unknown;
}): DecisionControls {
  // Multi-select state for combat; reset whenever a new decision arrives.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pendingBlocker, setPendingBlocker] = useState<string | null>(null);
  const [blocks, setBlocks] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    setSelected(new Set());
    setPendingBlocker(null);
    setBlocks(new Map());
  }, [pending?.request_id]);
  const clearSelection = useCallback(() => {
    setSelected(new Set());
    setBlocks(new Map());
    setPendingBlocker(null);
  }, []);

  const kind = pending?.kind ?? "choice";
  const onBoard = pending !== null && ON_BOARD.has(kind);
  // Only refs that resolve to something visible become on-board controls;
  // anything else is offered as a button so no legal option is ever unreachable.
  const visible = useMemo(() => {
    const ids = new Set<string>();
    const players = new Set<string>();
    for (const p of board ?? []) {
      players.add(p.name);
      for (const c of [...(p.hand ?? []), ...(p.battlefield ?? [])]) if (c.id) ids.add(c.id);
    }
    return { ids, players };
  }, [board]);
  const refMap = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending) for (const o of pending.options) if (o.ref?.card && visible.ids.has(o.ref.card)) m.set(o.ref.card, o);
    return m;
  }, [pending, visible]);
  // Mana sources (ref kind "mana") are offered at every priority window so you
  // can float mana before casting and decide what pays; they are tappable but
  // never lit, and never count as "something to play".
  const manaIds = useMemo(() => new Set([...refMap].filter(([, o]) => o.ref?.kind === "mana").map(([id]) => id)), [refMap]);
  const playable = refMap.size - manaIds.size;
  const playerTargets = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending && kind === "target")
      for (const o of pending.options) {
        const shown = o.ref?.player ? display[o.ref.player] ?? o.ref.player : undefined;
        if (shown && visible.players.has(shown)) m.set(shown, o);
      }
    return m;
  }, [pending, kind, visible, display]);
  const incoming = useMemo(
    () => new Set((pending?.incoming_attackers ?? []).map((a) => a.id).filter((x): x is string => !!x)),
    [pending],
  );
  const passOption = pending?.options.find((o) => o.id === "no");
  const allOption = pending?.options.find((o) => o.id === "atk:all");
  // Options with no card on the board to tap (players are handled separately).
  const looseOptions = (pending?.options ?? []).filter(
    (o) =>
      o.id !== "no" &&
      o.id !== "atk:all" &&
      !(o.ref?.card && refMap.has(o.ref.card)) &&
      !(o.ref?.player && playerTargets.has(o.ref.player)),
  );

  // "Why can't I target that?" — for creature-target prompts, name the
  // creatures the engine did NOT offer when an obvious keyword explains it.
  // The engine's possibleTargets carries no reasons, so this derives the
  // obvious ones (hexproof/shroud/protection) from current rules text.
  const notTargetable = useMemo(() => {
    if (!pending || kind !== "target" || !board || !/creature/i.test(pending.message)) return [] as { card: BoardCard; reason: string }[];
    const out: { card: BoardCard; reason: string }[] = [];
    for (const p of board)
      for (const c of p.battlefield ?? []) {
        if (!c.id || refMap.has(c.id)) continue;
        if (c.power === undefined && c.toughness === undefined) continue;
        const kws = keywordsIn(c.rules ?? cards.get(c.name)?.oracle_text?.split("\n"));
        const reason = kws.has("shroud")
          ? "shroud"
          : kws.has("hexproof") && !p.is_you
            ? "hexproof"
            : kws.has("protection")
              ? "protection"
              : null;
        if (reason) out.push({ card: c, reason });
      }
    return out.slice(0, 4);
  }, [pending, kind, board, refMap, cards]);

  // Names the pending prompt may mention as plain text (option refs, incoming
  // attackers, everything on the board): NamedText links exactly these.
  const knownNames = useMemo(() => {
    const names = new Set<string>();
    for (const o of pending?.options ?? []) if (o.ref?.name) names.add(o.ref.name);
    for (const a of pending?.incoming_attackers ?? []) if (a.name) names.add(a.name);
    for (const c of byId.values()) names.add(c.name);
    return names;
  }, [pending, byId]);
  // Option name → the card to open: the live permanent when the ref is on the
  // board (granted abilities, counters), else the printed card by name.
  const cardForOption = useCallback((o: DecisionOption) => (o.ref?.card ? byId.get(o.ref.card) : undefined), [byId]);

  const answer = useCallback(
    (choice: string) => {
      if (pending) sendDecision(pending.request_id, choice);
    },
    [pending, sendDecision],
  );

  const onTap = useCallback(
    (card: BoardCard) => {
      const id = card.id;
      if (!pending || !id) return;
      switch (kind) {
        case "priority":
        case "target":
        case "mana": {
          const opt = refMap.get(id);
          if (opt) answer(opt.id);
          return;
        }
        case "attackers": {
          if (!refMap.has(id)) return;
          setSelected((prev) => {
            const next = new Set(prev);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
          });
          return;
        }
        case "blockers": {
          if (refMap.has(id)) {
            // Your creature: pick it (or un-assign it if already blocking).
            if (blocks.has(id)) {
              setBlocks((prev) => {
                const next = new Map(prev);
                next.delete(id);
                return next;
              });
              return;
            }
            setPendingBlocker((cur) => (cur === id ? null : id));
            return;
          }
          if (incoming.has(id) && pendingBlocker) {
            const blocker = pendingBlocker;
            setBlocks((prev) => new Map(prev).set(blocker, id));
            setPendingBlocker(null);
          }
          return;
        }
      }
    },
    [pending, kind, refMap, answer, blocks, incoming, pendingBlocker],
  );

  const marks = useMemo<CardMarks>(() => {
    if (!onBoard) return highlight.size ? { ...NO_MARKS, highlight } : NO_MARKS;
    const actionable = new Set([...refMap.keys()].filter((id) => !manaIds.has(id)));
    if (kind === "blockers" && pendingBlocker) {
      // Every incoming attacker is a candidate; legality is the engine's call
      // (an illegal pair is left unassigned and said so, or becomes the
      // engine's own "select attacker to block" question).
      for (const id of incoming) actionable.add(id);
    }
    const attacking = new Set<string>(pending?.already_attacking ?? []);
    if (kind === "blockers") for (const id of incoming) attacking.add(id);
    return {
      actionable,
      selected: kind === "attackers" ? selected : pendingBlocker ? new Set([pendingBlocker]) : new Set(),
      attacking,
      blocks,
      highlight,
      mana: manaIds,
    };
  }, [onBoard, kind, refMap, manaIds, pendingBlocker, incoming, pending, selected, blocks, highlight]);

  return {
    kind,
    onBoard,
    refMap,
    manaIds,
    playable,
    playerTargets,
    incoming,
    passOption,
    allOption,
    looseOptions,
    notTargetable,
    knownNames,
    cardForOption,
    answer,
    onTap,
    marks,
    selected,
    blocks,
    pendingBlocker,
    clearSelection,
  };
}
