import { useEffect, useState } from "react";
import { listDecks, setMyMats } from "./api";
import { AUTO, commanderKey, MATS, swatchStyle } from "./mats";
import type { DeckSummary, MatChoice, MatPrefs } from "./types";

/**
 * The account page's playmat section (docs/board-ui.md "Playmats"): your
 * default mat as a row of swatches, commander art over it or not, whether
 * opponents see it, and one choice per commander of the decks you own —
 * the mat a game shows for you is the one for the commander you're playing,
 * else the default. Every change saves the whole record.
 */
const AUTO_CHOICE: MatChoice = { style: AUTO, art: false };

function Swatches({ value, onChange }: { value: MatChoice; onChange: (c: MatChoice) => void }) {
  return (
    <div className="mat-swatches" role="radiogroup" aria-label="Playmat">
      <button
        type="button"
        role="radio"
        aria-checked={value.style === AUTO}
        className={`mat-swatch mat-auto ${value.style === AUTO ? "on" : ""}`}
        title="Auto: the felt of your commander's colour identity"
        onClick={() => onChange({ ...value, style: AUTO })}
      >
        Auto
      </button>
      {MATS.map((m) => (
        <button
          key={m.id}
          type="button"
          role="radio"
          aria-checked={value.style === m.id}
          className={`mat-swatch ${value.style === m.id ? "on" : ""}`}
          style={swatchStyle(m.id)}
          title={m.hint}
          onClick={() => onChange({ ...value, style: m.id })}
        >
          {m.name}
        </button>
      ))}
    </div>
  );
}

export function MatSettings({ initial, onError }: { initial: MatPrefs | undefined; onError: (e: unknown) => void }) {
  const [prefs, setPrefs] = useState<MatPrefs>(initial ?? { default: null, by_commander: {}, share: true });
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  useEffect(() => {
    listDecks().then(setDecks).catch(() => {});
  }, []);
  const save = (next: MatPrefs) => {
    setPrefs(next);
    setMyMats(next).then(setPrefs).catch(onError);
  };
  const def = prefs.default ?? AUTO_CHOICE;
  // Every distinct commander (or partner pair) across your decks, once.
  const commanders = [...new Map(decks.filter((d) => d.commanders.length).map((d) => [commanderKey(d.commanders), d.commanders])).entries()];

  return (
    <>
      <h3>Your playmat</h3>
      <p className="muted">
        The felt behind your board, for you and (unless you say otherwise) for the people you play with. A mat is a colour, not a picture; "commander art" lays your commander's art under the cards.
      </p>
      <Swatches value={def} onChange={(c) => save({ ...prefs, default: c })} />
      <label className="setting-check">
        <input type="checkbox" checked={def.art} onChange={(e) => save({ ...prefs, default: { ...def, art: e.target.checked } })} />
        <span>
          Commander art <span className="muted">· your commander's art, darkened, under the cards</span>
        </span>
      </label>
      <label className="setting-check">
        <input type="checkbox" checked={prefs.share} onChange={(e) => save({ ...prefs, share: e.target.checked })} />
        <span>
          Others see my mat <span className="muted">· off keeps it to yourself: opponents get the plain felt for your board</span>
        </span>
      </label>
      {commanders.length > 0 && (
        <>
          <div className="decks-title mat-per-title">Per commander</div>
          <ul className="mat-rows">
            {commanders.map(([key, names]) => {
              const choice = prefs.by_commander[key];
              const set = (next: MatChoice | null) => {
                const by = { ...prefs.by_commander };
                if (next) by[key] = next;
                else delete by[key];
                save({ ...prefs, by_commander: by });
              };
              return (
                <li key={key} className="mat-row">
                  <span className="mat-swatch mat-dot" style={swatchStyle((choice ?? def).style)} aria-hidden />
                  <span className="mat-row-name">{names.join(" / ")}</span>
                  <select value={choice ? choice.style : ""} onChange={(e) => set(e.target.value ? { style: e.target.value, art: choice?.art ?? def.art } : null)}>
                    <option value="">Default</option>
                    <option value={AUTO}>Auto</option>
                    {MATS.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.name}
                      </option>
                    ))}
                  </select>
                  <label className="mat-row-art" title="Commander art under the cards for this commander">
                    <input type="checkbox" checked={(choice ?? def).art} onChange={(e) => set({ style: choice?.style ?? def.style, art: e.target.checked })} />
                    art
                  </label>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </>
  );
}
