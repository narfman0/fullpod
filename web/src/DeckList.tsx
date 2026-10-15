import { useState } from "react";
import type { SeatChoice } from "./NewGame";
import { Loading } from "./Loading";
import type { DeckSummary, Precon } from "./types";

export const COLORS: Record<string, string> = { W: "#f8f0d8", U: "#a9d0ec", B: "#b0a6a0", R: "#e49985", G: "#9ac6a0" };

/** A deck's colours, wherever a deck is listed. The letter is inside the pip
 *  because colour alone is not the information (WCAG 1.4.1): R and G are a
 *  red/green pair and B and W are grey against cream, so a colour-blind eye or
 *  a dim phone in sunlight reads the letters, not the dots. The strip is one
 *  `role="img"` with the letters as its name rather than five unlabelled
 *  spans, so a screen reader says "Colors: W U" once instead of nothing. */
export function Pips({ colors }: { colors: string | undefined }) {
  if (!colors) return null;
  return (
    <span className="pips" role="img" aria-label={`Colors: ${[...colors].join(" ")}`}>
      {[...colors].map((c) => (
        <span key={c} className="pip pip-sm" aria-hidden="true" style={{ background: COLORS[c] ?? "#ccc" }}>
          {c}
        </span>
      ))}
    </span>
  );
}

function same(a: SeatChoice | undefined, b: SeatChoice): boolean {
  if (!a || a.kind !== b.kind) return false;
  return a.kind === "random" || (a.kind === "deck" && b.kind === "deck" && a.deck_id === b.deck_id) || (a.kind === "precon" && b.kind === "precon" && a.precon_id === b.precon_id);
}

/**
 * One "Decks" list for picking what a seat plays — the new-game wizard and
 * the pod table share it: your decks first, then "Random precon" and the
 * precons, one filter over all of it. No "no decks yet" apology: the precons
 * are right there, and they are most people's first game. Either list `null`
 * is a list still loading (#85): the picker says so instead of "Precons · 0".
 */
export function DeckList({ decks, precons, selected, onPick }: { decks: DeckSummary[] | null; precons: Precon[] | null; selected?: SeatChoice; onPick: (c: SeatChoice) => void }) {
  const [q, setQ] = useState("");
  const hit = (s: string) => !q || s.toLowerCase().includes(q.toLowerCase());
  const mine = (decks ?? []).filter((d) => hit(`${d.name} ${d.commanders.join(" ")}`));
  const bundled = (precons ?? []).filter((p) => hit(`${p.name} ${p.commanders.join(" ")} ${p.set}`));
  const random: SeatChoice = { kind: "random" };
  if (decks === null || precons === null) {
    return (
      <div className="picker">
        <input type="search" aria-label="Filter decks" placeholder="Filter decks…" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="picker-list">
          <Loading what="Loading decks…" />
        </div>
      </div>
    );
  }
  return (
    <div className="picker">
      <input type="search" aria-label="Filter decks" placeholder="Filter decks…" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="picker-list">
        {mine.length > 0 && <div className="zone-label">Yours · {mine.length}</div>}

        {mine.map((d) => {
          const c: SeatChoice = { kind: "deck", deck_id: d.deck_id, name: d.name };
          return (
            <button key={d.deck_id} className={`picker-row ${same(selected, c) ? "on" : ""}`} onClick={() => onPick(c)}>
              <span className="picker-name">
                {d.name} <Pips colors={d.colors} />
              </span>
              <span className="muted">
                <span className="cmd-star">★</span> {d.commanders[0] ?? "no commander"} · {d.card_count} cards
              </span>
            </button>
          );
        })}
        <div className="zone-label">Precons · {precons.length}</div>
        {!q && (
          <button className={`picker-row ${same(selected, random) ? "on" : ""}`} onClick={() => onPick(random)}>
            <span className="picker-name">Random precon</span>
            <span className="muted">Surprise me</span>
          </button>
        )}
        {bundled.map((p) => {
          const c: SeatChoice = { kind: "precon", precon_id: p.precon_id, name: p.name };
          return (
            <button key={p.precon_id} className={`picker-row ${same(selected, c) ? "on" : ""}`} onClick={() => onPick(c)}>
              <span className="picker-name">
                {p.name} <Pips colors={p.colors} />
              </span>
              <span className="muted"><span className="cmd-star">★</span> {p.commanders.join(" & ")} · {p.set}</span>
            </button>
          );
        })}
        {q && mine.length + bundled.length === 0 && <div className="muted">No decks match.</div>}
      </div>
    </div>
  );
}
