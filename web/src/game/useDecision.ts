// The pending decision wired to the board: which cards and players are
// controls right now, the combat multi-select, what a tap means, and the
// marks the board draws. Every option comes from the engine's enumerated
// list; the client never decides legality (docs/board-ui.md "Decisions").
import { useCallback, useEffect, useMemo, useState } from "react";
import { type CardMarks, NO_MARKS } from "../Board";
import { keywordsIn } from "../keywords";
import { seatKey } from "../seats";
import type { BoardCard, BoardPlayer, Card, DecisionKind, DecisionOption, DecisionRequest, StackItem } from "../types";
import { type CantBlock, type CantBlockGroup, groupCantBlock } from "./blockReasons";
import { parseCost, producedOf, type Tally, tally } from "./manaPay";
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
  /** Answer this prompt with the engine's own first-listed trigger and leave
   *  the rest of the run to the engine, in its order — one round trip, the
   *  same `auto:0` the LLM pilots send (docs/board-ui.md "Trigger order:
   *  Auto-order"). */
  autoOrder: () => void;
  /** True on a priority window with more than one thing on the stack — worth
   *  offering "Pass all" (the server's "Pass until the stack resolves" hold,
   *  docs/board-ui.md "Pass all") instead of one pass per item. */
  canPassAll: boolean;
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
  /** mana (docs/board-ui.md "Paying with several sources"): the option ids
   *  picked so far — a source's, a floating colour's once per pip — what they
   *  make against the cost, whether they are still the seat's suggestion, the
   *  floating-mana chips, and Pay, which answers with the whole selection. */
  manaSelected: string[];
  manaTally: Tally;
  manaSuggested: boolean;
  poolOptions: { option: DecisionOption; selected: number; count: number }[];
  togglePool: (id: string) => void;
  payMana: () => void;
  /** A tap-menu pick: joins a mana selection, answers anything else. */
  pick: (id: string) => void;
}

export function useDecision({
  pending,
  board,
  seatOfLabel,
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
  /** Label -> seat id (`SeatIds.ofLabel`): only for an option from before
   *  options carried their seat (`ref.seat`, `defenders[].seat`). */
  seatOfLabel: Record<string, string>;
  cards: Map<string, Card>;
  byId: Map<string, BoardCard>;
  /** This seat's decklist (useCardReader), for the rest of a library search. */
  deckCards: DeckLine[];
  stackItems: StackItem[];
  /** Board ids glowing for a hovered log mention (useCardReader). */
  highlight: Set<string>;
  sendDecision: (requestId: string, choice: string) => unknown;
  /** The game is over / the socket is open: the "Pass all" run ends on
   *  either, since no next prompt is coming its way. */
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
  // A mana payment's selection: the prompt's option ids in pick order — a
  // source's, or a floating colour's once per pip (docs/board-ui.md "Paying
  // with several sources"). Pay sends them as one answer.
  const [manaSelected, setManaSelected] = useState<string[]>([]);

  const kind = pending?.kind ?? "choice";
  const onBoard = pending !== null && ON_BOARD.has(kind);
  // Only refs that resolve to something visible become on-board controls;
  // anything else is offered as a button so no legal option is ever unreachable.
  const visible = useMemo(() => {
    const ids = new Set<string>();
    const players = new Set<string>();
    for (const p of board ?? []) {
      players.add(seatKey(p));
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
    // A mana prompt lists one choice per ability, so a source with two (a
    // shock land's colours, Crystal Vein's tap or tap-and-sacrifice) is two
    // options on one card. It is tappable all the same: the tap picks the
    // one that fits what is still owed, and the card's menu the other
    // (docs/board-ui.md "Paying with several sources") — the first cut made
    // such a source a pair of buttons, each of which answered at once and
    // dropped the rest of the selection, one round per dual.
    return m;
  }, [cardOptions]);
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
  // The seat a player option points at: its own `seat`, else (an option
  // recorded before it carried one) the seat its label belongs to.
  const seatOf = useCallback((seat: string | undefined, label: string) => seat ?? seatOfLabel[label] ?? label, [seatOfLabel]);
  // Seat id -> the option that answers with that seat. Keyed by id, so two
  // seats sharing a label are two targets rather than the last one winning.
  const playerTargets = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending && kind === "target")
      for (const o of pending.options) {
        const seat = o.ref?.player ? seatOf(o.ref.seat, o.ref.player) : undefined;
        if (seat && visible.players.has(seat)) m.set(seat, o);
      }
    // A pod's attack with creatures selected (or "Everything" waiting): the
    // seat heads are where the selection is sent.
    if (pending && chooseDefender && (selected.size > 0 || allPending))
      for (const d of defenders) {
        const seat = d.kind === "player" ? seatOf(d.seat, d.name) : undefined;
        if (seat && visible.players.has(seat)) m.set(seat, { id: d.id, label: d.name, ref: { player: d.name, seat, kind: "defender" } });
      }
    return m;
  }, [pending, kind, visible, seatOf, chooseDefender, defenders, selected, allPending]);
  const incoming = useMemo(
    () => new Set((pending?.incoming_attackers ?? []).map((a) => a.id).filter((x): x is string => !!x)),
    [pending],
  );
  // The blockers window's `blocker` options by card. The same decision
  // carries everything else the person may do there (cast, a mana source,
  // an "any player may activate" ability — on an attacker, even); only a
  // `blocker` option is a creature that may block (report 32f3a1b6c0).
  const blockerOpts = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (kind !== "blockers") return m;
    for (const [id, opts] of cardOptions) {
      const o = opts.find((x) => x.ref?.kind === "blocker");
      if (o) m.set(id, o);
    }
    return m;
  }, [kind, cardOptions]);
  // Which attackers each blocker may block: the seat's `can_block` (the
  // engine's own per-pair check), every incoming attacker for a blocker
  // option that carries none. A blocker with none is dimmed with its reason.
  const legalBlocks = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const [id, o] of blockerOpts) m.set(id, new Set(o.ref?.can_block ?? incoming));
    return m;
  }, [blockerOpts, incoming]);
  const cantBlock = useMemo(
    () =>
      [...legalBlocks]
        .filter(([, can]) => can.size === 0)
        .map(([id]) => ({
          card: byId.get(id) ?? ({ id, name: blockerOpts.get(id)?.label ?? id } as BoardCard),
          reason: blockerOpts.get(id)?.ref?.block_reason ?? "can't block any attacker",
        })),
    [legalBlocks, byId, blockerOpts],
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
      !(kind === "mana" && o.pool) &&
      !(o.ref?.card && refMap.has(o.ref.card)) &&
      !(o.ref?.player && playerTargets.get(seatOf(o.ref.seat, o.ref.player)) === o),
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
  // target_type "ability", set only by DecisionRenderer.pickAbility). The
  // engine asks once per trigger still waiting; "Auto-order" is one answer
  // for the run: the first-listed trigger, sent as `auto:N`, which the seat
  // takes as "this one first, the rest in my order" and asks nothing more
  // (docs/engine.md "Remembered answers", `rest`). Nothing to keep client
  // side: a prompt that comes back is a new run (a trigger the person was
  // not asked about joined it), and the button is back with it.
  const isTriggerOrder = useCallback(
    (p: DecisionRequest | null) => !!p && p.kind === "target" && p.options.length > 0 && p.options.every((o) => o.ref?.kind === "ability"),
    [],
  );
  const canAutoOrder = isTriggerOrder(pending) && (pending?.options.length ?? 0) > 1;
  const autoOrder = useCallback(() => {
    if (!pending || !isTriggerOrder(pending)) return;
    const first = pending.options[0].id;
    sendDecision(pending.request_id, first.startsWith("idx:") ? `auto:${first.slice(4)}` : first);
  }, [pending, isTriggerOrder, sendDecision]);

  // "Pass all": clear a stack of several items (usually triggers) without a
  // pass per item. should_auto_pass (server) never fires with a non-empty
  // stack by design — this is the player saying so explicitly. It is the
  // server's "Pass until the stack resolves" hold (`pass_until:
  // stack_resolves`, sent by the panel): one rule for both, every pass on
  // the stream as a held pass, and the run survives a reload. The first cut
  // was a client effect answering "no" while the stack stayed a subset of
  // what it saw when pressed — which ended at every trigger the resolution
  // itself added (report 4e5cd87f03).
  const canPassAll = !!pending && pending.kind === "priority" && (pending.stack?.length ?? 0) > 1;

  // A mana prompt's options by id — sources (one per ability, so a dual is
  // two) and floating mana (one per colour, `pool`) — and what each adds to
  // the payment (docs/board-ui.md "Paying with several sources").
  const manaOptions = useMemo(() => {
    const m = new Map<string, DecisionOption>();
    if (pending?.kind === "mana") for (const o of pending.options) if (o.id !== "no") m.set(o.id, o);
    return m;
  }, [pending]);
  const manaCost = useMemo(() => parseCost(pending?.cost), [pending?.cost]);
  const tallyOf = useCallback((ids: string[]) => tally(kind === "mana" ? manaCost : null, ids.map((id) => producedOf(manaOptions.get(id)))), [kind, manaCost, manaOptions]);
  const manaTally = useMemo(() => tallyOf(manaSelected), [tallyOf, manaSelected]);
  // The suggestion arrives selected (the seat's own plan, floating mana
  // first); tapping changes it, and the bar says when it still stands.
  useEffect(() => {
    setManaSelected(pending?.kind === "mana" ? [...(pending.suggested ?? [])] : []);
  }, [pending?.request_id, pending?.kind, pending?.suggested]);
  const manaSuggested = useMemo(() => {
    const want = pending?.kind === "mana" ? pending.suggested ?? [] : [];
    return want.length > 0 && want.length === manaSelected.length && [...want].sort().join() === [...manaSelected].sort().join();
  }, [pending, manaSelected]);
  // The floating-mana chips: each colour once, with how many pips are selected of how many float.
  const poolOptions = useMemo(
    () => [...manaOptions.values()].filter((o) => o.pool).map((o) => ({ option: o, selected: manaSelected.filter((id) => id === o.id).length, count: o.pool?.count ?? 1 })),
    [manaOptions, manaSelected],
  );
  // A chip: off takes it out; on adds the pips the cost still wants from it
  // (one at least, never more than float) — the engine spends only what is owed.
  const togglePool = useCallback(
    (id: string) => {
      const o = manaOptions.get(id);
      if (!o?.pool) return;
      setManaSelected((prev) => {
        if (prev.includes(id)) return prev.filter((x) => x !== id);
        const rest = prev.filter((x) => x !== id);
        const need = Math.min(o.pool?.count ?? 1, Math.max(1, tallyOf(rest).short));
        return [...rest, ...Array<string>(need).fill(id)];
      });
    },
    [manaOptions, tallyOf],
  );
  // Pay: the whole selection as one answer (`pay:3,5,9,9`), which the seat
  // taps one engine round at a time with no further question — where the
  // first cut queued the picks client-side and answered each follow-up
  // prompt itself (#20, #51: the queue dropped on a resume, on a pick the
  // engine refused, on a board the render happened not to hold).
  const payMana = useCallback(() => {
    if (kind !== "mana" || !manaSelected.length) return;
    answer(`pay:${manaSelected.map((id) => id.replace(/^idx:/, "")).join(",")}`);
  }, [kind, manaSelected, answer]);
  // A tap-menu pick: on a mana prompt it joins the selection (the menu is how a
  // dual's other colour is chosen); anywhere else it answers.
  const pick = useCallback(
    (id: string) => {
      if (kind === "mana" && manaOptions.has(id)) {
        setManaSelected((prev) => (prev.includes(id) ? prev : [...prev, id]));
        return;
      }
      answer(id);
    },
    [kind, manaOptions, answer],
  );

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
          const opts = cardOptions.get(id) ?? [];
          if (!opts.length) return;
          const picked = opts.find((o) => manaSelected.includes(o.id));
          if (picked) {
            setManaSelected((prev) => prev.filter((x) => x !== picked.id));
            setCardMenu(null);
            return;
          }
          if (opts.length === 1) {
            setManaSelected((prev) => [...prev, opts[0].id]);
            return;
          }
          // Several abilities: the one that pays a pip still owed, when exactly
          // one kind of them does; otherwise the card's menu asks which.
          const short = manaTally.short;
          const fits = opts.filter((o) => tallyOf([...manaSelected, o.id]).short < short);
          const kinds = new Set(fits.map((o) => o.produces ?? o.detail ?? o.id));
          if (kinds.size === 1) {
            setManaSelected((prev) => [...prev, fits[0].id]);
            return;
          }
          setCardMenu((cur) => (cur === id ? null : id));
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
          // Pair first: with a blocker picked, a tap on an incoming attacker
          // is about blocking it, whatever else that card offers (an "any
          // player may activate" attacker is an option of yours too).
          if (pendingBlocker && incoming.has(id)) {
            if (legalBlocks.get(pendingBlocker)?.has(id)) {
              const blocker = pendingBlocker;
              setBlocks((prev) => new Map(prev).set(blocker, id));
              setPendingBlocker(null);
            }
            return;
          }
          if (blockerOpts.has(id)) {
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
          // Anything else the window offers on a card (an ability, a mana
          // source): what a tap does at priority — the card's menu for
          // several, the one option answered otherwise.
          if ((cardOptions.get(id)?.length ?? 0) > 1) {
            setCardMenu((cur) => (cur === id ? null : id));
            return;
          }
          const opt = refMap.get(id);
          if (opt) answer(opt.id);
          return;
        }
      }
    },
    [pending, kind, refMap, cardOptions, answer, blocks, incoming, pendingBlocker, legalBlocks, blockerOpts, chooseDefender, defenders, assignDefender, assigned, manaSelected, manaTally, tallyOf],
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
      selected: kind === "attackers" ? selected : kind === "mana" ? new Set(manaSelected.map((id) => manaOptions.get(id)?.ref?.card).filter((x): x is string => !!x)) : pendingBlocker ? new Set([pendingBlocker]) : chosen,
      attacking,
      blocks,
      highlight,
      mana: manaIds,
      menu: openMenu,
      dimmed,
    };
  }, [onBoard, kind, refMap, manaIds, pendingBlocker, incoming, legalBlocks, pending, selected, blocks, highlight, manaSelected, manaOptions, assigned, chooseDefender, allPending, defenders, openMenu]);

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
    autoOrder,
    canPassAll,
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
    manaSuggested,
    poolOptions,
    togglePool,
    payMana,
    pick,
  };
}
