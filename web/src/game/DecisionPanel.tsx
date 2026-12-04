// How a pending decision is answered: the slim action bar for on-board kinds
// (the cards are the controls), the button panel for everything else, and
// the widgets they share (docs/board-ui.md "Decisions").
import { type ReactNode, useEffect, useState } from "react";
import { withPeek } from "../CardPeek";
import { NamedText, NameLink, type MentionContext } from "../LogText";
import { ManaText } from "../ManaText";
import type { BoardCard, BoardPlayer, DecisionOption, DecisionRequest, PassUntilKind, StackItem } from "../types";
import { useLongPress } from "../useLongPress";
import type { RestCard } from "./restOfDeck";
import { NAMED_LIMIT } from "./blockReasons";
import { PASS_UNTIL_STOPS, passUntilTitle } from "./passUntil";
import type { DecisionControls } from "./useDecision";

/** A decision button: one control, one action. Press to answer; read the card
 *  behind it the way you read a card on the board — hover (desktop), hold or
 *  right-click — never by a second target inside the button. Keyboard
 *  activation (Enter/Space, `click` with detail 0) answers; pointer clicks are
 *  already handled by the press. Labels are "name (action · cost)". */
export function OptionButton({ o, card, ctx, onAnswer }: { o: DecisionOption; card?: BoardCard; ctx: MentionContext; onAnswer: (id: string) => void }) {
  const name = o.ref?.name;
  const target = name ? (card ?? { name }) : undefined;
  const press = useLongPress(
    () => onAnswer(o.id),
    target
      ? () => {
          void ctx.ensure(target.name);
          ctx.open(target);
        }
      : undefined,
  );
  return (
    <button title={o.detail} {...withPeek(press, target && ctx.peek?.(target))} onClick={(e) => e.detail === 0 && onAnswer(o.id)}>
      <ManaText text={o.label} />
      <AnswerDetail o={o} />
    </button>
  );
}

/** What a two-way answer does, under its label: venture's fork carries each
 *  room's text ("Forge — When you enter this room, put two +1/+1 counters on
 *  target creature.") so the choice is not two bare room names (issue #101).
 *  Only a yes/no answer shows it; elsewhere `detail` is rules text for the
 *  tooltip. The label is not said twice. */
export function AnswerDetail({ o }: { o: DecisionOption }) {
  if (!o.detail || (o.id !== "yes" && o.id !== "no")) return null;
  const lead = `${o.label} — `;
  const text = o.detail.startsWith(lead) ? o.detail.slice(lead.length) : o.detail;
  return (
    <small className="answer-detail">
      <ManaText text={text} />
    </small>
  );
}

/** The rest of your deck around a library search (docs/board-ui.md "The rest
 *  of your deck, dimmed"). The legal cards are the buttons above; these are
 *  the ones the engine did not offer, so they are not controls — a press
 *  reads the card (the same card sheet every option opens) and answers
 *  nothing. Inferred, never fetched, and absent when the inference couldn't
 *  be trusted (`restOfDeck`). */
function RestOfDeck({ rest, ctx }: { rest: RestCard[]; ctx: MentionContext }) {
  const total = rest.reduce((n, c) => n + c.count, 0);
  return (
    <div className="rest-of-deck">
      <span className="muted">
        The rest of your deck — {total} card{total === 1 ? "" : "s"}, none of them legal here. Tap one to read it.
      </span>
      {rest.map((c) => (
        <RestOfDeckCard key={c.name} name={c.name} count={c.count} ctx={ctx} />
      ))}
    </div>
  );
}

function RestOfDeckCard({ name, count, ctx }: { name: string; count: number; ctx: MentionContext }) {
  const card = { name };
  const read = () => {
    void ctx.ensure(name);
    ctx.open(card);
  };
  return (
    <button className="rest-card" type="button" title={`${name} — read only`} onClick={read} {...ctx.peek?.(card)}>
      {name}
      {count > 1 && <span className="muted"> ×{count}</span>}
    </button>
  );
}

/** Distribute a total across items (Selvala: "Distribute mana among colors"):
 *  one stepper per item within its bounds; Confirm when the total is in range.
 *  Answers `amts:a,b,c`, the same id a quick option uses. */
export function MultiAmount({ items, totalMin, totalMax, onAnswer }: { items: { description: string; min: number; max: number; default: number }[]; totalMin: number; totalMax: number; onAnswer: (id: string) => void }) {
  const [vals, setVals] = useState<number[]>(() => items.map((i) => i.default));
  const total = vals.reduce((a, b) => a + b, 0);
  const ok = total >= totalMin && total <= totalMax && vals.every((v, i) => v >= items[i].min && v <= items[i].max);
  const bump = (i: number, d: number) => setVals((v) => v.map((x, j) => (j === i ? Math.max(items[i].min, Math.min(items[i].max, x + d)) : x)));
  return (
    <div className="multi-amount">
      {items.map((it, i) => (
        <div key={i} className="multi-amount-row">
          <ManaText text={it.description} className="multi-amount-name" />
          <button type="button" onClick={() => bump(i, -1)} disabled={vals[i] <= it.min} aria-label={`less ${it.description}`}>−</button>
          <span className="multi-amount-val">{vals[i]}</span>
          <button type="button" onClick={() => bump(i, +1)} disabled={vals[i] >= it.max} aria-label={`more ${it.description}`}>+</button>
        </div>
      ))}
      <div className="multi-amount-foot">
        <span className={`muted ${ok ? "" : "bad"}`}>
          {total} of {totalMin === totalMax ? totalMax : `${totalMin}–${totalMax}`}
        </span>
        <button className="primary" disabled={!ok} onClick={() => onAnswer(`amts:${vals.join(",")}`)}>Confirm</button>
      </div>
    </div>
  );
}

/** Pick a number in [min, max] (Fireball's X, "how many?"): a stepper and the
 *  number typed, answering `amt:N` like the quick buttons beside it. */
export function Amount({ min, max, onAnswer }: { min: number; max: number; onAnswer: (id: string) => void }) {
  const [val, setVal] = useState<number>(min);
  const ok = val >= min && val <= max;
  return (
    <div className="multi-amount">
      <div className="multi-amount-row">
        <span className="multi-amount-name muted">{min}–{max}</span>
        <button type="button" onClick={() => setVal((v) => Math.max(min, v - 1))} disabled={val <= min} aria-label="less">−</button>
        <input className="amount-input" type="number" min={min} max={max} value={val} onChange={(e) => setVal(Number(e.target.value))} />
        <button type="button" onClick={() => setVal((v) => Math.min(max, v + 1))} disabled={val >= max} aria-label="more">+</button>
        <button className="primary" disabled={!ok} onClick={() => onAnswer(`amt:${val}`)}>Confirm</button>
      </div>
    </div>
  );
}

/** "T31 Combat/Declare Attackers (Mayael)" -> "Declare attackers · Mayael's turn".
 *  The engine sends phase/step; the step is what names the window (the five
 *  combat steps share one phase), so it is shown, falling back to the phase
 *  when there is no slash ("Precombat Main/Precombat Main" reads the same).
 *  The engine's turn number is dropped: it counts every player's turn, so it
 *  means nothing at a table; the header shows the round (`game/rounds.ts`). */
export function prettyContext(ctx: string | undefined, youName: string | undefined): string {
  if (!ctx) return "";
  const m = ctx.match(/^T(\d+)\s*([^(]*)(?:\(([^)]*)\))?/);
  if (!m) return ctx;
  const [phasePart, stepPart] = m[2].split("/");
  const phase = (stepPart?.trim() || phasePart).toLowerCase().replace(/_/g, " ").trim();
  const whose = m[3] ? (m[3] === youName ? "your turn" : `${m[3]}'s turn`) : "";
  return [phase && phase.charAt(0).toUpperCase() + phase.slice(1), whose].filter(Boolean).join(" · ");
}

interface PanelProps {
  d: DecisionControls;
  pending: DecisionRequest;
  /** The turn/phase line, already prettified. */
  ctx: string;
  mentionCtx: MentionContext;
  /** The last decision the socket refused, if any. */
  sendError: string | null;
}

/** The Pass button of a priority window is a split button: the Pass half
 *  passes on a press, and a hold on it (or right-click, or a phone
 *  long-press — `useLongPress`, the same hold as reading a card) opens the
 *  "Pass until…" menu; the ▾ half opens the menu on a plain tap, so the menu
 *  is findable without knowing about the hold (docs/board-ui.md "Hold
 *  Pass"). Keyboard activation (`click` with detail 0) passes. */
function PassButton({ label, onPass, onMenu }: { label: string; onPass: () => void; onMenu: () => void }) {
  const press = useLongPress(onPass, onMenu);
  return (
    <span className="split">
      <button className="primary pass-hold" title="Pass priority (hold for the pass-until menu)" {...press} onClick={(e) => e.detail === 0 && onPass()}>
        {label}
      </button>
      <button className="primary" title="Pass until a chosen window…" aria-label="Pass until a chosen window" aria-haspopup="menu" onClick={onMenu}>
        ▾
      </button>
    </span>
  );
}

/** Where a held Pass can jump to. The previous seat is the one whose turn
 *  comes right before yours — the highest `turn_order` on the board (the
 *  engine's own cycle; the server's hold reads the same field), whose end
 *  step is the last window before your untap. */
function PassUntilMenu({ board, stackItems, onPick, onCancel }: { board: BoardPlayer[] | null; stackItems: StackItem[]; onPick: (until: PassUntilKind) => void; onCancel: () => void }) {
  const others = board?.filter((p) => !p.is_you) ?? [];
  const prev = others.length
    ? others.some((p) => typeof p.turn_order === "number")
      ? others.reduce((a, b) => ((b.turn_order ?? -1) > (a.turn_order ?? -1) ? b : a), others[0])
      : others[others.length - 1] // an older record: the last listed
    : null;
  return (
    <div className="pass-until" role="menu">
      <PassUntilItem kind="my_turn" onPick={onPick}>Pass until my turn</PassUntilItem>
      {prev && <PassUntilItem kind="prev_end_step" onPick={onPick}>Pass until {prev.name}'s end step</PassUntilItem>}
      {stackItems.length > 0 && <PassUntilItem kind="stack_resolves" onPick={onPick}>Pass until the stack resolves</PassUntilItem>}
      <button className="link" onClick={onCancel}>Cancel</button>
    </div>
  );
}

/** One held-Pass menu item: where it passes to, and under it the one line
 *  of where it stops short (`PASS_UNTIL_STOPS`), so "until my turn" ending
 *  at an attack is on the item, not a surprise (docs/board-ui.md "Pass all"). */
function PassUntilItem({ kind, onPick, children }: { kind: PassUntilKind; onPick: (until: PassUntilKind) => void; children: ReactNode }) {
  return (
    <button role="menuitem" className="pass-until-item" title={passUntilTitle(kind)} onClick={() => onPick(kind)}>
      {children}
      <small>{PASS_UNTIL_STOPS[kind]}</small>
    </button>
  );
}

/** A Yes/No that can be held: the answer on a tap, and on a hold (or
 *  right-click, or a phone long-press — the same gesture as the Pass button's
 *  "Pass until…") the "always" menu, which answers and lets the engine answer
 *  every repeat of this question itself (docs/board-ui.md "Remembered answers"). */
function ConfirmButton({ o, onAnswer, onAlways }: { o: DecisionOption; onAnswer: (id: string) => void; onAlways: (id: string) => void }) {
  const press = useLongPress(
    () => onAnswer(o.id),
    () => onAlways(o.id),
  );
  return (
    <button className="pass-hold" title={`${o.label} — hold to answer this question the same way every time`} {...press} onClick={(e) => e.detail === 0 && onAnswer(o.id)}>
      <ManaText text={o.label} />
      <AnswerDetail o={o} />
    </button>
  );
}

/** What a held Yes/No can be remembered for: the copy that asked — the engine
 *  keys that memory by the asking ability, so a second Soul's Attendant is
 *  asked once of its own — or the question itself, whatever asks it. */
function AlwaysMenu({ label, forAbility, source, onPick, onCancel }: { label: string; forAbility: boolean; source?: string; onPick: (scope: "" | ":text") => void; onCancel: () => void }) {
  return (
    <div className="pass-until" role="menu">
      {forAbility && (
        <button role="menuitem" onClick={() => onPick("")}>
          Always {label} for this {source ?? "ability"}
        </button>
      )}
      <button role="menuitem" onClick={() => onPick(":text")}>
        Always {label} for this question
      </button>
      <button className="link" onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}

/** A "Pass until…" hold that survived this question (`pending.holding`, the
 *  server's `decision_meta`): blocks and targets are asked, and the driver
 *  goes back to passing once they are answered — so this is where the player
 *  can drop the hold first, the F3 to the hold's F9 (docs/board-ui.md "Hold
 *  Pass"). Stopping answers nothing, so the request still says `holding`
 *  afterwards: `stopped` (the `hold_ended` message after it) is what turns the
 *  note into the answer to the tap. */
function HoldingNote({ holding, stopped, onStop }: { holding: string; stopped?: boolean; onStop?: () => void }) {
  if (stopped) return <span className="muted holding-note">{" · "}Hold stopped</span>;
  return (
    <span className="muted holding-note">
      {" · "}Still {holding} after this
      {onStop && (
        <>
          {" · "}
          <button className="link" title="Drop the hold and be asked at every stop again" onClick={onStop}>
            Stop
          </button>
        </>
      )}
    </span>
  );
}

/** The engine's word on why the answer just given came back (`pending.note`
 *  on anything but a mana prompt, whose note is advice and stays where it
 *  was). On a target it is the refusal of the pick: Ground Seal makes a
 *  graveyard card untargetable, the engine says so and asks the same
 *  question again — which read as a dead button until the prompt said it
 *  (#94, docs/board-ui.md "A refused target says why"). Its own row above
 *  the prompt — outside the bar's `.action-text`, whose three-line cap would
 *  clip it on a phone; a status, remounted with each question, so a second
 *  refusal is announced like the first. */
export function Refusal({ pending, names, ctx }: { pending: DecisionRequest; names: Iterable<string>; ctx: MentionContext }) {
  if (!pending.note || pending.kind === "mana") return null;
  return (
    <div key={pending.request_id} className="decision-refused" role="status">
      {pending.kind === "target" && <strong>That target was refused — </strong>}
      <NamedText text={pending.note} names={names} ctx={ctx} />
    </div>
  );
}

/** On-board kinds: a slim sticky bar that says what to tap, plus the options with nothing on the board to tap. */
export function ActionBar({ d, pending, ctx, mentionCtx, sendError, stackItems, board, onPassUntil, onStopHolding, holdStopped, onTakeBack }: PanelProps & { stackItems: StackItem[]; board: BoardPlayer[] | null; onPassUntil: (until: PassUntilKind) => void; onStopHolding?: () => void; holdStopped?: boolean; onTakeBack?: () => void }) {
  const { kind, playable, manaIds, selected, pendingBlocker, blocks, knownNames, notTargetable, canAutoOrder, autoOrder, canPassAll, looseOptions, rest, cardForOption, answer, allOption, passOption, manaSelected, manaTally, manaSuggested, poolOptions, togglePool, payMana, defenders, assigned, allPending, attackEverything, cantBlockGroups, nothingCanBlock, shortBlocks } = d;
  // A pod's attack (docs/board-ui.md "Attacking at a pod"): with more than one
  // defender each attacker names its target — the selection is sent to a
  // seat head (or a planeswalker) with a tap, and the declaration is the
  // assignments. With one defender the engine assigns it and the selection
  // goes as it always did. The engine's empty re-ask once everything is
  // attacking is a confirm: one "Done" button.
  const chooseDefender = kind === "attackers" && defenders.length > 1;
  const confirmAttack = kind === "attackers" && !!pending.confirm;
  const defenderName = (id: string) => defenders.find((x) => x.id === id)?.name ?? id;
  const attackAnswer = () =>
    chooseDefender
      ? `atk:${[...assigned].map(([a, def]) => `${a}>${def}`).join(",")}`
      : `atk:${[...selected].join(",")}`;
  const attackCount = chooseDefender ? assigned.size : selected.size;
  const attackTargets = chooseDefender ? [...new Set(assigned.values())].map(defenderName) : [];
  // The held-Pass menu, closed again with the window it was opened on.
  const [passMenu, setPassMenu] = useState(false);
  useEffect(() => setPassMenu(false), [pending.request_id]);
  const canPassUntil = kind === "priority";
  return (
    <div className="action-bar">
      <Refusal pending={pending} names={knownNames} ctx={mentionCtx} />
      <div className="action-text">
        {ctx && <span className="action-ctx">{ctx}</span>}
        {kind === "priority" &&
          (stackItems.length ? (
            <span>
              <strong>{stackItems[0].name}</strong>
              {stackItems[0].owner ? ` (${stackItems[0].owner})` : ""} will resolve — respond or pass.
            </span>
          ) : (
            <span>
              {playable ? "Tap a glowing card to play it." : "Nothing to play."}
              {manaIds.size > 0 && <span className="muted"> Tap a land first to choose what pays.</span>}
            </span>
          ))}
        {kind === "attackers" && confirmAttack && <span>Everything is attacking.</span>}
        {kind === "attackers" && !confirmAttack && !chooseDefender && <span>Tap creatures to attack{selected.size ? ` · ${selected.size} chosen` : ""}.</span>}
        {kind === "attackers" && !confirmAttack && chooseDefender && (
          <span>
            {allPending ? "Everything attacks — now tap who." : selected.size ? `Now tap who ${selected.size === 1 ? "it attacks" : "they attack"}.` : "Tap creatures to attack, then the seat they attack."}
            {assigned.size > 0 && <span className="muted"> · {assigned.size} at {attackTargets.join(", ")}</span>}
          </span>
        )}
        {kind === "blockers" && nothingCanBlock && <span>Nothing you have can block.</span>}
        {kind === "blockers" && !nothingCanBlock && (
          <span>
            {pendingBlocker ? "Now tap the attacker it blocks." : "Tap a blocker, then the attacker."}
            {blocks.size ? ` · ${blocks.size} assigned` : ""}
          </span>
        )}
        {kind === "blockers" && shortBlocks.length > 0 && (
          // Menace: the engine would discard a lone blocker at confirm.
          <span className="muted bad">
            {" · "}
            {shortBlocks.map((s) => `${s.name} needs ${s.min} or more blockers`).join(", ")}
          </span>
        )}
        {kind === "blockers" &&
          // Why creatures are dimmed (docs/board-ui.md "Blocking"): the seat's
          // reason, once per reason — a few are named, a board of tokens is
          // counted (the dimmed cards are the list; each card's sheet says why).
          cantBlockGroups.map((g) => (
            <span className="muted" key={g.reason}>
              {" · "}
              {g.cards.length > NAMED_LIMIT ? (
                `${g.cards.length} creatures `
              ) : (
                g.cards.map((c, i) => (
                  <span key={c.id ?? i}>
                    {i > 0 && (i === g.cards.length - 1 ? " and " : ", ")}
                    <NameLink name={c.name} card={c} ctx={mentionCtx} />
                    {i === g.cards.length - 1 && " "}
                  </span>
                ))
              )}
              <NamedText text={g.reason} names={knownNames} ctx={mentionCtx} />
            </span>
          ))}
        {kind === "target" && (
          // Dividing damage: what each target takes and what Done does, in
          // place of the engine's "selected 1 of 3, min 1" (docs/board-ui.md "Dividing damage").
          <NamedText text={pending.divide?.text ?? pending.message.replace(/^\[[^\]]*\]\s*/, "")} names={knownNames} ctx={mentionCtx} />
        )}
        {kind === "target" && pending.source && (
          <span className="muted">
            {" — "}
            <NameLink name={pending.source.name} card={sourceCard(pending, board)} ctx={mentionCtx} />
          </span>
        )}
        {kind === "target" && !pending.divide && (pending.chosen?.length ?? 0) > 0 && (
          <span className="muted">
            {" · "}
            {pending.chosen!.length} chosen{pending.done_text ? ` — ${pending.done_text} keeps them` : ""}
          </span>
        )}
        {kind === "target" && notTargetable.length > 0 && (
          <span className="muted">
            {" · Not targetable — "}
            {notTargetable.map((n, i) => (
              <span key={n.card.id ?? i}>
                {i > 0 && ", "}
                <NameLink name={n.card.name} card={n.card} ctx={mentionCtx} />: {n.reason}
              </span>
            ))}
          </span>
        )}
        {kind === "mana" && (
          // The seat's suggested payment opens selected: Pay takes it, a tap
          // on a source adds or removes it, a chip spends or keeps floating
          // mana (docs/board-ui.md "Paying with several sources").
          <span>
            Pay {pending.cost ? <ManaText text={pending.cost} /> : "the cost"}
            {pending.paying_for ? <> for <strong>{pending.paying_for}</strong></> : null}
            {manaSuggested ? ": suggested payment selected — Pay, or tap to change it." : manaSelected.length ? "." : ": tap the sources."}
            {manaSelected.length > 0 && (
              <span className={`muted ${manaTally.missing ? "bad" : ""}`}>
                {" · "}
                {manaTally.made} of {manaTally.owed || "?"} mana
                {manaTally.missing ? ` · nothing selected makes {${manaTally.missing}}` : ""}
              </span>
            )}
          </span>
        )}
        {kind === "mana" && pending.note && <span className="muted"> {pending.note}</span>}
        {pending.holding && <HoldingNote holding={pending.holding} stopped={holdStopped} onStop={onStopHolding} />}
        {sendError && <span className="decision-error"> {sendError}</span>}
      </div>
      <div className="action-buttons">
        {looseOptions.map((o) => (
          <OptionButton key={o.id} o={o} card={cardForOption(o)} ctx={mentionCtx} onAnswer={answer} />
        ))}
        {kind === "attackers" && !confirmAttack && (
          <>
            {allOption && !allPending && <button onClick={attackEverything}>Everything</button>}
            <button className="primary" disabled={!attackCount || (chooseDefender && selected.size > 0)} onClick={() => answer(attackAnswer())}>
              Attack{attackCount ? ` with ${attackCount}` : ""}
            </button>
          </>
        )}
        {kind === "blockers" && !nothingCanBlock && (
          <button
            className="primary"
            disabled={!blocks.size || shortBlocks.length > 0}
            onClick={() => answer(`blk:${[...blocks].map(([b, a]) => `${b}:${a}`).join(",")}`)}
          >
            Declare {blocks.size || ""} block{blocks.size === 1 ? "" : "s"}
          </button>
        )}
        {kind === "mana" &&
          poolOptions.map(({ option, selected: n, count }) => (
            // Floating mana of one colour: a chip, on for the pips it spends.
            <button key={option.id} className={`chip ${n ? "on" : ""}`} title={`${count} floating`} onClick={() => togglePool(option.id)}>
              <ManaText text={option.label} /> {n ? `${n}/${count}` : `×${count}`}
            </button>
          ))}
        {kind === "mana" && (
          <button className="primary" disabled={!manaSelected.length || !manaTally.covered} onClick={payMana}>
            Pay{manaSelected.length ? ` with ${manaSelected.length}` : ""}
          </button>
        )}
        {kind === "priority" && pending.can_take_back && onTakeBack && (
          // Mana tapped at this window, not yet spent: untap it (XMage's UNDO;
          // docs/game-runtime.md "Undo"). Gone once you pass, play a land or cast.
          <button onClick={onTakeBack} title="Untap the mana you tapped at this window">
            ↶ Take back
          </button>
        )}
        {canAutoOrder && <button onClick={autoOrder} title="This trigger first, the rest in the engine's order">Auto-order</button>}
        {canPassAll && !passMenu && (
          // The menu's "Pass until the stack resolves", one tap: a held pass
          // through every item here and the triggers their resolving adds.
          <button title={passUntilTitle("stack_resolves")} onClick={() => onPassUntil("stack_resolves")}>
            Pass all
          </button>
        )}
        {passOption && canPassUntil && passMenu && (
          <PassUntilMenu
            board={board}
            stackItems={stackItems}
            onPick={(until) => {
              setPassMenu(false);
              onPassUntil(until);
            }}
            onCancel={() => setPassMenu(false)}
          />
        )}
        {passOption && canPassUntil && !passMenu && (
          <PassButton label={passOption.label.replace(" / decline", "")} onPass={() => answer("no")} onMenu={() => setPassMenu(true)} />
        )}
        {passOption && !canPassUntil && (
          <button className={(pending.chosen?.length && pending.done_text) || confirmAttack || (kind === "blockers" && nothingCanBlock) ? "primary" : undefined} onClick={() => answer("no")}>
            {
              // A several-targets prompt with picks made: the engine's own button
              // ("Done") keeps them; before any pick, and on a mana prompt, "no" backs out.
              kind === "target" && pending.chosen?.length && pending.done_text
                ? pending.done_text
                : kind === "target" || kind === "mana"
                  ? "Cancel"
                  : passOption.label.replace(" / decline", "")
            }
          </button>
        )}
      </div>
      {rest && rest.length > 0 && <RestOfDeck rest={rest} ctx={mentionCtx} />}
    </div>
  );
}

/** The live card behind a prompt's source, when it is on the board (docs/board-ui.md "Prompts name their source"). */
function sourceCard(pending: DecisionRequest, board: BoardPlayer[] | null): BoardCard | undefined {
  const id = pending.source?.id;
  if (!id) return undefined;
  for (const p of board ?? []) for (const c of [...(p.battlefield ?? []), ...(p.hand ?? []), ...(p.graveyard ?? [])]) if (c.id === id) return c;
  return undefined;
}

/** Every other kind: the message and one button per option (plus the amount widgets). */
export function ButtonPanel({ d, pending, ctx, mentionCtx, sendError, board, onStopHolding, holdStopped }: PanelProps & { board?: BoardPlayer[] | null; onStopHolding?: () => void; holdStopped?: boolean }) {
  const { kind, knownNames, cardForOption, answer, rest } = d;
  // A searchable list (a creature type, ~300 items): a filter box over the
  // buttons, cleared with each new decision (docs/board-ui.md "List questions").
  const [filter, setFilter] = useState("");
  useEffect(() => setFilter(""), [pending.request_id]);
  const needle = filter.trim().toLowerCase();
  const shown = pending.searchable && needle ? pending.options.filter((o) => o.id === "no" || o.label.toLowerCase().includes(needle)) : pending.options;
  // "Always answer this the same way" (docs/board-ui.md "Remembered answers"):
  // a hold on Yes or No, the gesture the Pass button already has. Offered only
  // where the engine sent something to remember the answer by; the menu takes
  // the buttons' place until a pick or Cancel, and closes with the question.
  const canRemember = kind === "confirm" && !!pending.auto_answer_text;
  const [always, setAlways] = useState<DecisionOption | null>(null);
  useEffect(() => setAlways(null), [pending.request_id]);
  return (
    <div className="decision">
      {ctx && <div className="action-ctx">{ctx}</div>}
      <Refusal pending={pending} names={knownNames} ctx={mentionCtx} />
      <div className="decision-message">
        <NamedText text={pending.message.replace(/^\[[^\]]*\]\s*/, "").replace(/\s*Your hand:.*$/, "")} names={knownNames} ctx={mentionCtx} />
        {pending.source && (
          <span className="muted">
            {" — "}
            <NameLink name={pending.source.name} card={sourceCard(pending, board ?? null)} ctx={mentionCtx} />
          </span>
        )}
        {pending.sub_message && <span className="muted"> {pending.sub_message}</span>}
        {pending.holding && <HoldingNote holding={pending.holding} stopped={holdStopped} onStop={onStopHolding} />}
      </div>
      {kind === "multi_amount" && pending.items && <MultiAmount items={pending.items} totalMin={pending.total_min ?? 0} totalMax={pending.total_max ?? 0} onAnswer={answer} />}
      {kind === "amount" && pending.max !== undefined && pending.max - (pending.min ?? 0) > 2 && <Amount min={pending.min ?? 0} max={pending.max} onAnswer={answer} />}
      {pending.searchable && (
        <input
          className="choice-filter"
          type="search"
          placeholder={`Filter ${pending.options.length} choices…`}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          autoFocus
        />
      )}
      <div className="decision-options">
        {always ? (
          <AlwaysMenu
            label={always.label}
            forAbility={!!pending.original_id}
            source={pending.source?.name}
            onPick={(scope) => answer(`always:${always.id}${scope}`)}
            onCancel={() => setAlways(null)}
          />
        ) : (
          shown.map((o) =>
            canRemember && (o.id === "yes" || o.id === "no") ? (
              <ConfirmButton key={o.id} o={o} onAnswer={answer} onAlways={() => setAlways(o)} />
            ) : (
              <OptionButton key={o.id} o={o} card={cardForOption(o)} ctx={mentionCtx} onAnswer={answer} />
            ),
          )
        )}
        {pending.searchable && needle && shown.every((o) => o.id === "no") && <span className="muted">Nothing matches "{filter}".</span>}
      </div>
      {rest && rest.length > 0 && <RestOfDeck rest={rest} ctx={mentionCtx} />}
      {sendError && <div className="decision-error">{sendError}</div>}
    </div>
  );
}
