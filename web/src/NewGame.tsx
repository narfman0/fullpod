import { useEffect, useMemo, useState } from "react";
import { getDeck, getStatus, listAIDecks, listDecks, listPrecons } from "./api";
import { BRACKETS } from "./brackets";
import { DeckList, Pips } from "./DeckList";
import { DEFAULT_RULES, TableRulesPicker } from "./TableRules";
import type { AIDeckSummary, DeckSummary, Features, GameCreate, Precon, TableRules, Visibility } from "./types";

/** Your seat: one of your decks, a bundled precon, a generated deck (the deck
 *  view's "Play"), or a random precon. */
export type SeatChoice =
  | { kind: "deck"; deck_id: string; name: string }
  | { kind: "precon"; precon_id: string; name: string }
  | { kind: "ai_deck"; deck_id: string; name: string }
  | { kind: "random" };
/** One AI opponent seat. `cpu` = XMage's built-in AI pilots it (free, no LLM).
 *  `deck` is one of your own decks — the list you built or a variant of it, with
 *  the gameplan it carries (`docs/ai-opponents.md` "Your own deck as the opponent's"). */
export type OpponentChoice = (
  | { kind: "random" }
  | { kind: "bracket"; bracket: number }
  | { kind: "ai_deck"; deck_id: string; name: string }
  | { kind: "precon"; precon_id: string; name: string }
  | { kind: "deck"; deck_id: string; name: string }
) & { cpu?: boolean };

export interface GameSetup {
  mode: "single" | "multi";
  seat: SeatChoice;
  opponents: OpponentChoice[];
  /** Who may watch: public (the default for a solo game) or private. */
  visibility?: Visibility;
  /** The table's rules (free mulligans, who goes first); the engine's own when absent. */
  rules?: TableRules;
}

/** The brackets an opponent seat can be dealt from the registry. Bracket 1 is
 *  what the precons are, so "Random precon" is that shelf; bracket 5 is out of
 *  scope for a curated pool that Haiku pilots (#42). */
export const OFFERED_BRACKETS = [2, 3, 4];

export function setupToConfig(s: GameSetup): GameCreate {
  const seat =
    s.seat.kind === "deck"
      ? { deck_id: s.seat.deck_id }
      : s.seat.kind === "precon"
        ? { precon_id: s.seat.precon_id }
        : s.seat.kind === "ai_deck"
          ? { ai_deck_id: s.seat.deck_id }
          : {};
  const opponents = s.opponents.map((o) => ({
    ...(o.kind === "bracket"
      ? { bracket: o.bracket }
      : o.kind === "ai_deck"
        ? { ai_deck_id: o.deck_id }
        : o.kind === "precon"
          ? { precon_id: o.precon_id }
          : o.kind === "deck"
            ? { deck_id: o.deck_id }
            : {}),
    cpu: !!o.cpu,
  }));
  return { seat, opponents, ...(s.visibility ? { visibility: s.visibility } : {}), ...(s.rules ? { rules: s.rules } : {}) };
}

function seatLabel(s: SeatChoice): string {
  return s.kind === "random" ? "a random precon" : s.name;
}

function opponentLabel(o: OpponentChoice, llm = true): string {
  const deck = o.kind === "random" ? "Random precon" : o.kind === "bracket" ? `Bracket ${o.bracket} · ${BRACKETS[o.bracket]}` : o.kind === "deck" ? `${o.name} (your deck)` : o.name;
  return o.cpu && llm ? `${deck} (XMage AI)` : deck;
}

/** Pick a precon from the list with a filter. */
function PreconPicker({ precons, onPick }: { precons: Precon[]; onPick: (p: Precon) => void }) {
  const [q, setQ] = useState("");
  const rows = precons.filter((p) => !q || `${p.name} ${p.commanders.join(" ")} ${p.set}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="picker">
      <input autoFocus={window.matchMedia("(min-width: 761px)").matches} placeholder="Filter precons…" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="picker-list">
        {rows.map((p) => (
          <button key={p.precon_id} className="picker-row" onClick={() => onPick(p)}>
            <span className="picker-name">{p.name} <Pips colors={p.colors} /></span>
            <span className="muted"><span className="cmd-star">★</span> {p.commanders.join(" & ")} · {p.set}</span>
          </button>
        ))}
        {rows.length === 0 && <div className="muted">No precons match.</div>}
      </div>
    </div>
  );
}

/**
 * New game wizard: mode → your deck → opponents → start.
 * Everything is a plain choice object; the server resolves decks. A bracket
 * seat draws from the golden registry (docs/golden-decks.md); nothing is
 * generated at request time, so a bracket with no deck is simply not offered.
 */
export function NewGame({
  features = { llm: true },
  initial,
  costUsd,
  onStart,
  onClose,
}: {
  features?: Features;
  initial?: Partial<GameSetup>;
  /** What each LLM opponent in a game costs the account (docs/credits.md);
   *  the start button says the total before it spends anything. */
  costUsd?: number;
  onStart: (setup: GameSetup) => Promise<void>;
  onClose: () => void;
}) {
  const llm = features.llm;
  const llmLocked = !!features.llmLocked;
  const [step, setStep] = useState<1 | 2 | 3>(initial?.seat ? 3 : 1);
  const [mode, setMode] = useState<"single" | "multi">(initial?.mode ?? "single");
  const [seat, setSeat] = useState<SeatChoice>(initial?.seat ?? { kind: "random" });
  // With LLM opponents off, every seat is XMage's AI (the server coerces this too).
  const [opponents, setOpponents] = useState<OpponentChoice[]>(() =>
    (initial?.opponents ?? [{ kind: "random" }]).map((o) => (llm ? o : { ...o, cpu: true })),
  );
  const [visibility, setVisibility] = useState<Visibility>(initial?.visibility ?? "public");
  const [rules, setRules] = useState<TableRules>(initial?.rules ?? DEFAULT_RULES);
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [precons, setPrecons] = useState<Precon[]>([]);
  const [aiDecks, setAiDecks] = useState<AIDeckSummary[]>([]);
  const [picking, setPicking] = useState<null | { for: "opp"; i: number; what: "precon" | "ai_deck" | "deck" }>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Cold box: the server holds the start request while the engine boots; say so.
  const [warming, setWarming] = useState(false);

  useEffect(() => {
    listDecks().then(setDecks);
    listPrecons().then(setPrecons);
    listAIDecks().then(setAiDecks);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const byBracket = useMemo(() => {
    const m = new Map<number, AIDeckSummary[]>();
    for (const d of aiDecks) m.set(d.bracket, [...(m.get(d.bracket) ?? []), d]);
    return m;
  }, [aiDecks]);

  const setOpp = (i: number, o: OpponentChoice) => setOpponents((prev) => prev.map((x, j) => (j === i ? { ...o, cpu: x.cpu } : x)));
  const setCpu = (i: number, cpu: boolean) => setOpponents((prev) => prev.map((x, j) => (j === i ? { ...x, cpu } : x)));

  // "Match my bracket": picking one of your decks defaults still-random
  // opponent seats to your deck's estimated bracket, when the registry has
  // decks there. The wizard offers brackets 2-4 only, so a bracket-1 deck
  // keeps random precons (the bracket-1 shelf) and a bracket-5 deck gets
  // the strongest the registry has.
  const [matched, setMatched] = useState<string | null>(null);
  useEffect(() => {
    if (seat.kind !== "deck" || matched === seat.deck_id) return;
    const deckId = seat.deck_id;
    getDeck(deckId)
      .then((d) => {
        const est = d.validation?.bracket?.bracket;
        const b = est ? Math.min(est, OFFERED_BRACKETS[OFFERED_BRACKETS.length - 1]) : 0;
        if (!OFFERED_BRACKETS.includes(b) || !byBracket.get(b)?.length) return;
        setOpponents((prev) => prev.map((o) => (o.kind === "random" ? { kind: "bracket", bracket: b, cpu: o.cpu } : o)));
        setMatched(deckId);
      })
      .catch(() => {});
  }, [seat, matched, byBracket]);

  const start = async () => {
    setStarting(true);
    setError(null);
    let poll: ReturnType<typeof setInterval> | null = null;
    try {
      const check = () => getStatus().then((s) => setWarming(s.engine === "warming")).catch(() => {});
      void check();
      poll = setInterval(check, 4000);
      await onStart({ mode, seat, opponents, visibility, rules });
    } catch (e) {
      setError(String(e));
      setStarting(false);
    } finally {
      if (poll) clearInterval(poll);
      setWarming(false);
    }
  };

  const summary = `${seatLabel(seat)} vs ${opponents.map((o) => opponentLabel(o, llm)).join(", ")}`;

  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet wizard" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="New game">
        <div className="sheet-grip" />
        <div className="wizard-steps">
          {(["Mode", "Your deck", "Opponents"] as const).map((label, i) => (
            <button key={label} className={`wizard-step ${step === i + 1 ? "on" : ""}`} onClick={() => setStep((i + 1) as 1 | 2 | 3)}>
              {i + 1}. {label}
            </button>
          ))}
        </div>

        <div className="wizard-body">
          {step === 1 && (
            <div className="wizard-pane">
              <button className={`choice ${mode === "single" ? "on" : ""}`} onClick={() => { setMode("single"); setStep(2); }}>
                <b>Single player</b>
                <span className="muted">You vs 1–3 AI pilots</span>
              </button>
              <button className="choice" disabled title="Coming soon — see the friends & multiplayer task">
                <b>Multiplayer</b>
                <span className="muted">Invite friends to a table (coming soon)</span>
              </button>
            </div>
          )}

          {step === 2 && (
            <div className="wizard-pane">
              <div className="zone-label">Decks</div>
              <DeckList decks={decks} precons={precons} selected={seat} onPick={(c) => { setSeat(c); setStep(3); }} />
            </div>
          )}

          {step === 3 && !picking && (
            <div className="wizard-pane">
              <div className="opp-count">
                <span className="muted">AI opponents</span>
                {[1, 2, 3].map((n) => (
                  <button key={n} className={opponents.length === n ? "on" : ""} onClick={() => setOpponents((prev) => (prev.length >= n ? prev.slice(0, n) : [...prev, ...Array(n - prev.length).fill({ kind: "random", cpu: !llm })]))}>
                    {n}
                  </button>
                ))}
              </div>
              <div className="opp-count">
                <span className="muted">Who can watch</span>
                <button className={visibility === "public" ? "on" : ""} title="Anyone signed in may open the game and its replay (hands hidden)" onClick={() => setVisibility("public")}>Public</button>
                <button className={visibility === "private" ? "on" : ""} title="Only you and the host see this game — in History, replays, everywhere" onClick={() => setVisibility("private")}>Private</button>
              </div>
              <TableRulesPicker rules={rules} onChange={setRules} cpu={opponents.some((o) => o.cpu)} />
              {opponents.map((o, i) => (
                <div key={i} className="opp-seat">
                  <div className="zone-label">Seat {i + 1} · {opponentLabel(o, llm)}</div>
                  {(llm || llmLocked) && (
                    <div className="opp-options opp-pilot">
                      <span className="muted">Pilot:</span>
                      <button
                        className={!o.cpu ? "on" : ""}
                        disabled={llmLocked}
                        title={llmLocked ? "LLM opponents are part of the paid plan — ask the host" : "Claude Haiku pilot with a per-deck gameplan (costs API tokens)"}
                        onClick={() => setCpu(i, false)}
                      >
                        LLM{llmLocked ? " 🔒" : ""}
                      </button>
                      <button className={o.cpu ? "on" : ""} title="XMage's built-in computer player — free, instant, weaker" onClick={() => setCpu(i, true)}>XMage AI (free)</button>
                    </div>
                  )}
                  <div className="opp-options">
                    <button className={o.kind === "random" ? "on" : ""} onClick={() => setOpp(i, { kind: "random" })}>Random precon</button>
                    {OFFERED_BRACKETS.map((b) => (
                      <button
                        key={b}
                        className={o.kind === "bracket" && o.bracket === b ? "on" : ""}
                        disabled={!byBracket.get(b)?.length}
                        title={byBracket.get(b)?.length ? `A random one of the ${byBracket.get(b)!.length} reviewed deck(s) at bracket ${b} · ${BRACKETS[b]}` : `No reviewed deck at bracket ${b} on this server yet`}
                        onClick={() => setOpp(i, { kind: "bracket", bracket: b })}
                      >
                        B{b}
                      </button>
                    ))}
                    <button className={o.kind === "precon" ? "on" : ""} onClick={() => setPicking({ for: "opp", i, what: "precon" })}>Precon…</button>
                    {aiDecks.length > 0 && (
                      <button className={o.kind === "ai_deck" ? "on" : ""} onClick={() => setPicking({ for: "opp", i, what: "ai_deck" })}>Generated…</button>
                    )}
                    {seat.kind === "deck" && (
                      <button
                        className={o.kind === "deck" && o.deck_id === seat.deck_id ? "on" : ""}
                        title="Your deck against itself — the same list in this seat, piloted by whichever pilot you picked above"
                        onClick={() => setOpp(i, { kind: "deck", deck_id: seat.deck_id, name: seat.name })}
                      >
                        Mirror
                      </button>
                    )}
                    {decks.length > 0 && (
                      <button
                        className={o.kind === "deck" && !(seat.kind === "deck" && o.deck_id === seat.deck_id) ? "on" : ""}
                        title="One of your own decks in this seat — the list as it stands, with the gameplan it carries"
                        onClick={() => setPicking({ for: "opp", i, what: "deck" })}
                      >
                        Your decks…
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          {step === 3 && picking?.for === "opp" && picking.what === "precon" && (
            <PreconPicker precons={precons} onPick={(p) => { setOpp(picking.i, { kind: "precon", precon_id: p.precon_id, name: p.name }); setPicking(null); }} />
          )}
          {step === 3 && picking?.for === "opp" && picking.what === "deck" && (
            <div className="picker">
              <p className="muted">Your deck in the opponent's seat: the same list you would sit down with, and the gameplan on it if you wrote or generated one — otherwise its pilot gets a generated plan.</p>
              <div className="picker-list">
                {decks.map((d) => (
                  <button key={d.deck_id} className="picker-row" onClick={() => { setOpp(picking.i, { kind: "deck", deck_id: d.deck_id, name: d.name }); setPicking(null); }}>
                    <span className="picker-name">{d.name} <Pips colors={d.colors} /></span>
                    <span className="muted"><span className="cmd-star">★</span> {d.commanders[0] ?? "no commander"}{d.bracket ? ` · bracket ${d.bracket}` : ""}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {step === 3 && picking?.for === "opp" && picking.what === "ai_deck" && (
            <div className="picker">
              <div className="picker-list">
                {aiDecks.map((d) => (
                  <button key={d.deck_id} className="picker-row" onClick={() => { setOpp(picking.i, { kind: "ai_deck", deck_id: d.deck_id, name: d.name }); setPicking(null); }}>
                    <span className="picker-name">{d.name} <Pips colors={d.colors} /></span>
                    <span className="muted"><span className="cmd-star">★</span> {d.commander} · bracket {d.bracket}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="wizard-foot">
          {picking ? (
            <button onClick={() => setPicking(null)}>← Back</button>
          ) : (
            <>
              <span className="muted wizard-summary">{summary}</span>
              {error && <span className="gen-error">{error}</span>}
              <button className="primary" disabled={starting || step < 3} onClick={start}>
                {starting
                  ? warming
                    ? "Warming up the engine… your game starts automatically"
                    : "Starting…"
                  : costUsd !== undefined && opponents.some((o) => !o.cpu)
                    ? `Start game · ~$${(costUsd * opponents.filter((o) => !o.cpu).length).toFixed(2)}`
                    : "Start game"}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
