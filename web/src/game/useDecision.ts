// The pending decision wired to the board: which cards and players are
// controls right now, the combat multi-select, what a tap means, and the
// marks the board draws. Every option comes from the engine's enumerated
// list; the client never decides legality (docs/board-ui.md "Decisions").
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type CardMarks, NO_MARKS } from "../Board";
import { keywordsIn } from "../keywords";
import type { BoardCard, BoardPlayer, Card, DecisionKind, DecisionOption, DecisionRequest, StackItem } from "../types";
import { type CantBlock, type CantBlockGroup, groupCantBlock } from "./blockReasons";
import { parseCost, parseMade, parseProduced, type Tally, tally } from "./manaPay";
import { type DeckLine, type RestCard, restOfDeck } from "./restOfDeck";

// Kinds where the board itself is the control; everything else is buttons.
const ON_BOARD = new Set(["priority", "attackers", "blockers", "target", "mana"]);

export interface DecisionControls {
  kind: DecisionKind;
  /** The board is the control (tap cards / players); false = a button panel. */
  onBoard: boolean;
  /** Options whose card is visible on the board, by card id (the first, when
   *  a card carries several — the rest are in `cardOptions`). */
  refMap: Map<string, DecisionOption>;
  /** Every option a visible card carries, by card id: more than one means the
   *  tap opens the card's menu (docs/board-ui.md "Several activations on one card"). */
  cardOptions: Map<string, DecisionOption[]>;
  /** The card whose tap-menu is open, if any, and what it offers. */
  cardMenu: string | null;
  cardMenuOptions: DecisionOption[];
  closeCardMenu: () => void;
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
  /** A library search (the server's `search_zone: "hidden"`): the rest of your
   *  deck around the legal options — read-only, and null whenever it can't be
   *  worked out (docs/board-ui.md "The rest of your deck, dimmed"). */
  rest: RestCard[] | null;
  notTargetable: { card: BoardCard; reason: string }[];
  /** blockers (docs/board-ui.md "Blocking"): the attackers each of your
   *  creatures may block (the seat's `can_block`); those that can block none,
   *  with why; whether none can block anything; and each attacker that needs
   *  more blockers than it has (menace), which holds the declaration. */
  legalBlocks: Map<string, Set<string>>;
  cantBlock: CantBlock[];
  /** `cantBlock` by reason: what the bar says, one line per reason. */
  cantBlockGroups: CantBlockGroup[];
  /** Why the board dims this card right now (a blocker with no legal
   *  attacker), for the card sheet and the hover peek; undefined otherwise. */
  whyDimmed: (card: BoardCard) => string | undefined;
  nothingCanBlock: boolean;
  shortBlocks: { id: string; name: string; min: number }[];
  /** True when the pending decision is "which of your triggers goes on the
   *  stack next" with more than one still to order — the "Auto-order" button
   *  is worth showing. */
  canAutoOrder: boolean;
  /** True while a click on "Auto-order" is still answering a run of trigger-order
   *  prompts (docs/board-ui.md "Trigger order: Auto-order"). */
  autoOrdering: boolean;
  /** Answer this and every trigger-order prompt that follows it with the
   *  engine's own first-listed option, same as the CPU/LLM pilots do. */
  autoOrder: () => void;
  /** True on a priority window with more than one thing on the stack — worth
   *  offering "Pass all" instead of one pass per item. */
  canPassAll: boolean;
  /** True while "Pass all" is still passing through the stack it saw when pressed. */
  passingAll: boolean;
  /** Pass this priority window and every one after it, as long as the stack
   *  keeps shrinking and nothing new joins it. */
  passAll: () => void;
  /** attackers at a pod (docs/board-ui.md "Attacking at a pod"): the defenders
   *  the engine offers, more than one of which means each attacker names its
   *  target; who each selected-then-assigned creature attacks; and the seat
   *  heads / planeswalkers that are tappable to assign the selection. */
  defenders: NonNullable<DecisionRequest["defenders"]>;
  assigned: Map<string, string>;
  /** Assign the current selection (or "everything") to this defender's id. */
  assignDefender: (id: string) => void;
  /** "Everything" pressed with a defender still to pick. */
  allPending: boolean;
  attackEverything: () => void;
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
  /** mana: the sources picked so far (tap order), what they make against the cost, and Pay. */
  manaSelected: string[];
  manaTally: Tally;
  payMana: () => void;
}

export function useDecision({
  pending,
  board,
  display,
  cards,
  byId,
  deckCards,
  stackItems,
  highlight,
  sendDecision,
  finished = false,
  connected = true,
}: {
  pending: DecisionRequest | null;
  board: BoardPlayer[] | null;
  /** Engine usernames -> display names (game.created). */
  display: Record<string, string>;
  cards: Map<string, Card>;
  byId: Map<string, BoardCard>;
  /** This seat's decklist (useCardReader), for the rest of a library search. */
  deckCards: DeckLine[];
  stackItems: StackItem[];
  /** Board ids glowing for a hovered log mention (useCardReader). */
  highlight: Set<string>;
  sendDecision: (requestId: string, choice: string) => unknown;
  /** The game is over / the socket is open: the "Auto-order" and "Pass all"
   *  runs end on either, since no next prompt is coming their way. */
  finished?: boolean;
  connected?: boolean;
}): DecisionControls {
  // Multi-select state for combat; reset whenever a new decision arrives.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pendingBlocker, setPendingBlocker] = useState<string | null>(null);
  const [blocks, setBlocks] = useState<Map<string, string>>(new Map());
  // A pod's attack: attacker id -> defender id once a seat is tapped for the
  // selection; "Everything" waits for its seat the same way.
  const [assigned, setAssigned] = useState<Map<string, string>>(new Map());
  const [allPending, setAllPending] = useState(false);
  // The card whose tap-menu is open (its id), when the pending decision
  // offers several things to do with it.
  const [cardMenu, setCardMenu] = useState<string | null>(null);
  useEffect(() => {
    setSelected(new Set());
    setPendingBlocker(null);
    setBlocks(new Map());
    setAssigned(new Map());
    setAllPending(false);
    setCardMenu(null);
  }, [pending?.request_id]);
  const clearSelection = useCallback(() => {
    setSelected(new Set());
    setBlocks(new Map());
    setPendingBlocker(null);
    setAssigned(new Map());
    setAllPending(false);
    setCardMenu(null);
    setManaSelected((prev) => (prev.length ? [] : prev));
  }, []);
  // A mana payment is one decision to the person and several to the engine
  // (one source per prompt). Sources are picked in tap order; Pay sends the
  // first and queues the rest, and each follow-up prompt is answered from
  // the queue while the engine still offers what was queued. A queued source
  // the engine no longer offers (the rest got paid another way, a pick it
  // refused) drops the queue and the prompt is the person's again, with what
  // is left of the selection still selected (docs/board-ui.md "Paying with
  // several sources").
  const [manaSelected, setManaSelected] = useState<string[]>([]);
  const manaQueue = useRef<string[]>([]);
  const queueAnswered = useRef<string | null>(null);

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
      // Your own closed zones: a flashback in the graveyard or an adventure's
      // creature in exile is a play from there — the pile lights and the
      // viewer's card is the control (docs/board-ui.md "Closed zones").
      if (p.is_you) for (const c of [...(p.graveyard ?? []), ...(p.exile ?? [])]) if (c.id) ids.add(c.id);
      // The command zone's slots are controls too: a commander to cast, an
      // emblem with an ability (docs/board-ui.md "The command zone", "Emblems
      // and dungeons"). A public library top is a chip on the seat head that
      // reads the card and answers nothing, so its play stays a button.
      for (const c of p.commanders ?? []) if (typeof c !== "string" && c.id && (!c.zone || c.zone === "command")) ids.add(c.id);
      for (const o of p.command_zone ?? []) if (o.id) ids.add(o.id);
    }
    return { ids, players };
  }, [board]);
  // Every option a visible card carries. A card with more than one — a
  // creature with two activated abilities, a card castable two ways — is a
  // tap-menu rather than a single control (docs/board-ui.md "Several
  // activations on one card"): before that the last option quietly won the
  // card and the others were reachable nowhere.
  const cardOptions = useMemo(() => {
    const m = new Map<string, DecisionOption[]>();
    if (pending) for (const o of pending.options) if (o.ref?.card && visible.ids.has(o.ref.card)) m.set(o.ref.card, [...(m.get(o.ref.card) ?? []), o]);
    return m;
  }, [pending, visible]);
  const refMap = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    for (const [id, opts] of cardOptions) m.set(id, opts[0]);
    // A mana prompt lists one choice per ability, so a source with two
    // (Crystal Vein: tap, or tap and sacrifice) is two options on one card.
    // Picking a source is a selection there, not an answer, so the menu has
    // nothing to answer with: such a source stays a pair of buttons, each
    // labelled with its ability.
    if (pending?.kind === "mana") for (const [id, opts] of cardOptions) if (opts.length > 1) m.delete(id);
    return m;
  }, [pending?.kind, cardOptions]);
  // An open menu lives only as long as its card still offers several options.
  const openMenu = cardMenu !== null && (cardOptions.get(cardMenu)?.length ?? 0) > 1 ? cardMenu : null;
  // Mana sources (ref kind "mana") are offered at every priority window so you
  // can float mana before casting and decide what pays; they are tappable but
  // never lit, and never count as "something to play".
  const manaIds = useMemo(() => new Set([...refMap].filter(([, o]) => o.ref?.kind === "mana").map(([id]) => id)), [refMap]);
  const playable = refMap.size - manaIds.size;
  const defenders = useMemo(() => (kind === "attackers" ? pending?.defenders ?? [] : []), [pending, kind]);
  // More than one defender: the person names one per attacker; with one the engine assigns it.
  const chooseDefender = defenders.length > 1;
  const playerTargets = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending && kind === "target")
      for (const o of pending.options) {
        const shown = o.ref?.player ? display[o.ref.player] ?? o.ref.player : undefined;
        if (shown && visible.players.has(shown)) m.set(shown, o);
      }
    // A pod's attack with creatures selected (or "Everything" waiting): the
    // seat heads are where the selection is sent.
    if (pending && chooseDefender && (selected.size > 0 || allPending))
      for (const d of defenders) {
        const shown = d.kind === "player" ? display[d.name] ?? d.name : undefined;
        if (shown && visible.players.has(shown)) m.set(shown, { id: d.id, label: d.name, ref: { player: d.name, kind: "defender" } });
      }
    return m;
  }, [pending, kind, visible, display, chooseDefender, defenders, selected, allPending]);
  const incoming = useMemo(
    () => new Set((pending?.incoming_attackers ?? []).map((a) => a.id).filter((x): x is string => !!x)),
    [pending],
  );
  // Which attackers each blocker may block: the seat's `can_block` (the
  // engine's own per-pair check), every incoming attacker from an engine
  // that sends none. A blocker with none is dimmed with its reason.
  const legalBlocks = useMemo(() => {
    const m = new Map<string, Set<string>>();
    if (kind !== "blockers") return m;
    for (const [id, o] of refMap) m.set(id, new Set(o.ref?.can_block ?? incoming));
    return m;
  }, [kind, refMap, incoming]);
  const cantBlock = useMemo(
    () =>
      [...legalBlocks]
        .filter(([, can]) => can.size === 0)
        .map(([id]) => ({
          card: byId.get(id) ?? ({ id, name: refMap.get(id)?.label ?? id } as BoardCard),
          reason: refMap.get(id)?.ref?.block_reason ?? "can't block any attacker",
        })),
    [legalBlocks, byId, refMap],
  );
  // The bar says each reason once, for however many creatures share it
  // (`blockReasons.ts`); the per-creature answer is on the card itself.
  const cantBlockGroups = useMemo(() => groupCantBlock(cantBlock), [cantBlock]);
  const whyDimmed = useCallback((card: BoardCard) => (card.id ? cantBlock.find((n) => n.card.id === card.id)?.reason : undefined), [cantBlock]);
  const nothingCanBlock = legalBlocks.size > 0 && cantBlock.length === legalBlocks.size;
  // Menace ("can't be blocked except by two or more"): an attacker with some
  // blockers but too few would be discarded by the engine at confirm.
  const shortBlocks = useMemo(() => {
    const out: { id: string; name: string; min: number }[] = [];
    if (kind !== "blockers") return out;
    for (const a of pending?.incoming_attackers ?? []) {
      if (!a.id || !a.min_blockers || a.min_blockers < 2) continue;
      const n = [...blocks.values()].filter((x) => x === a.id).length;
      if (n > 0 && n < a.min_blockers) out.push({ id: a.id, name: a.name ?? a.id, min: a.min_blockers });
    }
    return out;
  }, [kind, pending, blocks]);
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

  // A search of a zone the board can't see — a library (docs/board-ui.md "The
  // rest of your deck, dimmed"): what the prompt does not offer, inferred from
  // the decklist. Only a search: every other decision shows nothing extra.
  const rest = useMemo(
    () =>
      pending?.search_zone === "hidden"
        ? restOfDeck({ mainboard: deckCards, board, stack: stackItems, options: pending.options })
        : null,
    [pending, board, stackItems, deckCards],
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
  // Which defenders an attacker may attack: its own subset when the engine gave one, else all.
  const mayAttack = useCallback(
    (attacker: string, defender: string) => {
      const sub = refMap.get(attacker)?.ref?.defenders;
      return !sub || sub.includes(defender);
    },
    [refMap],
  );
  const assignDefender = useCallback(
    (id: string) => {
      if (kind !== "attackers" || !pending) return;
      if (allPending) {
        answer(`atk:all>${id}`);
        return;
      }
      if (!selected.size) return;
      setAssigned((prev) => {
        const next = new Map(prev);
        for (const a of selected) if (mayAttack(a, id)) next.set(a, id);
        return next;
      });
      setSelected((prev) => new Set([...prev].filter((a) => !mayAttack(a, id))));
    },
    [kind, pending, allPending, selected, answer, mayAttack],
  );
  const attackEverything = useCallback(() => {
    if (!chooseDefender) {
      answer("atk:all");
      return;
    }
    // Every attacker lit as the selection, the seat tap to come.
    setAssigned(new Map());
    setSelected(new Set([...refMap.keys()].filter((id) => !manaIds.has(id))));
    setAllPending(true);
  }, [chooseDefender, answer, refMap, manaIds]);

  // Trigger order ("Pick triggered ability"): the engine offers one option
  // per still-unordered trigger, all with ref.kind "ability" — the only
  // place that ref kind is used (bridge_protocol._choice_ref, off
  // target_type "ability", set only by DecisionRenderer.pickAbility). A run
  // of these is answered one at a time; "Auto-order" answers the first with
  // the engine's own listed order (pilot.py's "idx:0" heuristic for CPU/LLM
  // seats) and keeps doing that for whatever trigger-order prompt follows,
  // until a decision that isn't one arrives. A null `pending` is not that:
  // the `decision.taken` for one prompt and the `decision.requested` for the
  // next are two stream messages, so there is always a render with nothing
  // pending between them (report b1e2a45dc3 — the mode ended there, one
  // answer per click). The run waits through it; only a decision of another
  // kind, the game ending or the connection going away ends it.
  const isTriggerOrder = useCallback(
    (p: DecisionRequest | null) => !!p && p.kind === "target" && p.options.length > 0 && p.options.every((o) => o.ref?.kind === "ability"),
    [],
  );
  const canAutoOrder = isTriggerOrder(pending) && (pending?.options.length ?? 0) > 1;
  const [autoOrdering, setAutoOrdering] = useState(false);
  const autoOrderedId = useRef<string | null>(null);
  useEffect(() => {
    if (!autoOrdering) return;
    if (finished || !connected) {
      setAutoOrdering(false);
      return;
    }
    if (!pending) return;
    if (!isTriggerOrder(pending)) {
      setAutoOrdering(false);
      return;
    }
    if (autoOrderedId.current === pending.request_id) return;
    autoOrderedId.current = pending.request_id;
    sendDecision(pending.request_id, pending.options[0].id);
  }, [autoOrdering, pending, finished, connected, isTriggerOrder, sendDecision]);
  const autoOrder = useCallback(() => {
    if (isTriggerOrder(pending)) setAutoOrdering(true);
  }, [pending, isTriggerOrder]);

  // "Pass all": clear a stack of several items (usually triggers) without a
  // pass per item. should_auto_pass (server) never fires with a non-empty
  // stack by design — this is the player saying so explicitly, so it must
  // stop the moment anything not already on the stack when pressed shows up
  // (someone responded), not just when the stack runs out. Between one pass
  // and the next window `pending` is null for a render (see Auto-order
  // above): the run waits through that rather than ending on it.
  // todo/pass-through-the-triggers-resolution-adds.md moves this run to the
  // server's `pass_until: stack_resolves` hold; until then it is this effect.
  const stackKey = (item: string | StackItem): string => (typeof item === "string" ? item : item.id ?? `${item.source_card ?? item.name}:${item.ability_text ?? ""}`);
  const isPriorityWithStack = useCallback((p: DecisionRequest | null) => !!p && p.kind === "priority" && !!p.stack && p.stack.length > 0, []);
  const canPassAll = isPriorityWithStack(pending) && (pending?.stack?.length ?? 0) > 1;
  const [passingAll, setPassingAll] = useState(false);
  const passAllKnown = useRef<Set<string> | null>(null);
  const passAllAnsweredId = useRef<string | null>(null);
  useEffect(() => {
    if (!passingAll) return;
    const known = passAllKnown.current;
    const stop = () => {
      setPassingAll(false);
      passAllKnown.current = null;
    };
    if (!known || finished || !connected) {
      stop();
      return;
    }
    if (!pending) return;
    if (!isPriorityWithStack(pending) || (pending.stack ?? []).some((item) => !known.has(stackKey(item)))) {
      stop();
      return;
    }
    if (passAllAnsweredId.current === pending.request_id) return;
    passAllAnsweredId.current = pending.request_id;
    answer("no");
  }, [passingAll, pending, finished, connected, isPriorityWithStack, answer]);
  const passAll = useCallback(() => {
    if (!isPriorityWithStack(pending)) return;
    passAllKnown.current = new Set((pending!.stack ?? []).map(stackKey));
    setPassingAll(true);
  }, [pending, isPriorityWithStack]);

  const manaCost = useMemo(() => parseCost(pending?.cost), [pending?.cost]);
  const manaTally = useMemo(
    () =>
      tally(
        kind === "mana" ? manaCost : null,
        // What the engine says the source makes, and only failing that the
        // rules text: a doubler on the board is in the first and can never be
        // in the second (report 3b9a9dfa92).
        manaSelected.map((id) => parseMade(refMap.get(id)?.produces) ?? parseProduced(refMap.get(id)?.detail)),
      ),
    [kind, manaCost, manaSelected, refMap],
  );
  const payMana = useCallback(() => {
    if (kind !== "mana" || !manaSelected.length) return;
    const [first, ...rest] = manaSelected;
    const opt = refMap.get(first);
    if (!opt) return;
    manaQueue.current = rest;
    setManaSelected([]);
    answer(opt.id);
  }, [kind, manaSelected, refMap, answer]);
  // Each new decision: a mana prompt takes the next queued source if it is
  // still offered; a prompt that isn't part of the payment (a colour to make)
  // keeps the queue; the next priority window ends it.
  useEffect(() => {
    if (!pending || queueAnswered.current === pending.request_id) return;
    if (kind === "mana") {
      const queued = manaQueue.current;
      if (!queued.length) return;
      queueAnswered.current = pending.request_id;
      const opt = refMap.get(queued[0]);
      if (opt) {
        manaQueue.current = queued.slice(1);
        sendDecision(pending.request_id, opt.id);
      } else {
        manaQueue.current = [];
        setManaSelected(queued.filter((id) => refMap.has(id)));
      }
      return;
    }
    if (kind === "priority" || kind === "attackers" || kind === "blockers" || kind === "target") {
      manaQueue.current = [];
      setManaSelected((prev) => (prev.length ? [] : prev));
    }
  }, [pending?.request_id, kind, refMap, sendDecision, pending]);

  const onTap = useCallback(
    (card: BoardCard) => {
      const id = card.id;
      if (!pending || !id) return;
      switch (kind) {
        case "priority":
        case "target": {
          // Several activations on one card: the tap opens the card's menu
          // (tapping it again closes it) instead of answering with one of
          // them — one tap meaning at a time, and the menu says which.
          if ((cardOptions.get(id)?.length ?? 0) > 1) {
            setCardMenu((cur) => (cur === id ? null : id));
            return;
          }
          const opt = refMap.get(id);
          if (opt) answer(opt.id);
          return;
        }
        case "mana": {
          if (!refMap.has(id)) return;
          setManaSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
          return;
        }
        case "attackers": {
          if (chooseDefender && !refMap.has(id) && defenders.some((d) => d.id === id)) {
            // A planeswalker or battle: assign the selection to it.
            assignDefender(id);
            return;
          }
          if (!refMap.has(id)) return;
          if (assigned.has(id)) {
            // Tapping an assigned attacker takes it back out of the declaration.
            setAssigned((prev) => {
              const next = new Map(prev);
              next.delete(id);
              return next;
            });
            return;
          }
          setAllPending(false);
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
            if (!legalBlocks.get(id)?.size) return; // dimmed: it can block nothing
            setPendingBlocker((cur) => (cur === id ? null : id));
            return;
          }
          if (incoming.has(id) && pendingBlocker && legalBlocks.get(pendingBlocker)?.has(id)) {
            const blocker = pendingBlocker;
            setBlocks((prev) => new Map(prev).set(blocker, id));
            setPendingBlocker(null);
          }
          return;
        }
      }
    },
    [pending, kind, refMap, cardOptions, answer, blocks, incoming, pendingBlocker, legalBlocks, chooseDefender, defenders, assignDefender, assigned],
  );

  const marks = useMemo<CardMarks>(() => {
    if (!onBoard) return highlight.size ? { ...NO_MARKS, highlight } : NO_MARKS;
    const actionable = new Set([...refMap.keys()].filter((id) => !manaIds.has(id)));
    // Blocking (docs/board-ui.md "Blocking"): a blocker that can block no
    // attacker is dimmed, not tappable; with a blocker picked, only the
    // attackers it may block light up and the rest dim.
    const dimmed = new Set<string>();
    if (kind === "blockers") {
      for (const [id, can] of legalBlocks) {
        if (can.size === 0 && !blocks.has(id)) {
          actionable.delete(id);
          dimmed.add(id);
        }
      }
      if (pendingBlocker) {
        const can = legalBlocks.get(pendingBlocker) ?? new Set<string>();
        for (const id of incoming) (can.has(id) ? actionable : dimmed).add(id);
      }
    }
    const attacking = new Set<string>(pending?.already_attacking ?? []);
    if (kind === "blockers") for (const id of incoming) attacking.add(id);
    if (kind === "attackers") {
      // Assigned attackers read as declared; a planeswalker or battle defender
      // is tappable while creatures are selected.
      for (const id of assigned.keys()) attacking.add(id);
      if (chooseDefender && (selected.size > 0 || allPending)) for (const d of defenders) if (d.kind !== "player") actionable.add(d.id);
    }
    // A several-targets prompt past its first pick: the engine's chosenTargets
    // stay marked while it asks for the next (a chosen card it re-offers is
    // tappable — that tap removes it, the engine's own rule).
    const chosen = kind === "target" ? new Set(pending?.chosen ?? []) : new Set<string>();
    return {
      actionable,
      selected: kind === "attackers" ? selected : kind === "mana" ? new Set(manaSelected) : pendingBlocker ? new Set([pendingBlocker]) : chosen,
      attacking,
      blocks,
      highlight,
      mana: manaIds,
      menu: openMenu,
      dimmed,
    };
  }, [onBoard, kind, refMap, manaIds, pendingBlocker, incoming, legalBlocks, pending, selected, blocks, highlight, manaSelected, assigned, chooseDefender, allPending, defenders, openMenu]);

  const closeCardMenu = useCallback(() => setCardMenu(null), []);

  return {
    kind,
    onBoard,
    refMap,
    cardOptions,
    cardMenu: openMenu,
    cardMenuOptions: openMenu ? cardOptions.get(openMenu) ?? [] : [],
    closeCardMenu,
    manaIds,
    playable,
    playerTargets,
    incoming,
    passOption,
    allOption,
    looseOptions,
    rest,
    notTargetable,
    legalBlocks,
    cantBlock,
    cantBlockGroups,
    whyDimmed,
    nothingCanBlock,
    shortBlocks,
    canAutoOrder,
    autoOrdering,
    autoOrder,
    canPassAll,
    passingAll,
    passAll,
    defenders,
    assigned,
    assignDefender,
    allPending,
    attackEverything,
    knownNames,
    cardForOption,
    answer,
    onTap,
    marks,
    selected,
    blocks,
    pendingBlocker,
    clearSelection,
    manaSelected,
    manaTally,
    payMana,
  };
}
