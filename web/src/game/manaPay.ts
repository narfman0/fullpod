// The running total of a mana payment: what the cost still asks for, what
// the selected sources make, and whether that covers it. Client-side and
// approximate on purpose — the engine is the judge of every payment; this
// only decides when "Pay" lights up and what the bar says. A source that
// reads oddly counts as one mana of unknown colour, so Pay is never held
// back by a rules text the parser doesn't know.

/** "{1}{G}{G}" -> the pips owed: generic count, coloured pips, colorless pips. */
export interface Cost {
  generic: number;
  colours: string[];
  colorless: number;
  /** Symbols the parser can't place ({X} unannounced, snow, hybrid): each is one mana of anything. */
  other: number;
}

const COLOURS = new Set(["W", "U", "B", "R", "G"]);

export function parseCost(text: string | undefined): Cost | null {
  if (!text) return null;
  const cost: Cost = { generic: 0, colours: [], colorless: 0, other: 0 };
  let any = false;
  for (const m of text.matchAll(/\{([^{}]+)\}/g)) {
    any = true;
    const sym = m[1].toUpperCase();
    if (/^\d+$/.test(sym)) cost.generic += Number(sym);
    else if (COLOURS.has(sym)) cost.colours.push(sym);
    else if (sym === "C") cost.colorless += 1;
    else cost.other += 1;
  }
  return any ? cost : null;
}

/** What one source makes when tapped, from its ability text ("{T}: Add {G}.", "{T}: Add one mana of any color."). */
export interface Produced {
  colours: string[];
  colorless: number;
  any: number;
}

export function parseProduced(ability: string | undefined): Produced {
  const out: Produced = { colours: [], colorless: 0, any: 0 };
  if (!ability) return { ...out, any: 1 };
  const after = ability.split(/\bAdd\b/i)[1];
  if (after === undefined) return { ...out, any: 1 };
  const clause = after.split(/[.]/)[0];
  const syms = [...clause.matchAll(/\{([^{}]+)\}/g)].map((m) => m[1].toUpperCase());
  if (syms.length) {
    for (const sym of syms) {
      if (COLOURS.has(sym)) out.colours.push(sym);
      else if (sym === "C") out.colorless += 1;
      else out.any += 1;
    }
  } else {
    // "one mana of any color", "two mana in any combination of colors", "{X} mana …"
    const n = /\btwo\b/i.test(clause) ? 2 : /\bthree\b/i.test(clause) ? 3 : 1;
    out.any += n;
  }
  if (!out.colours.length && !out.colorless && !out.any) out.any = 1;
  return out;
}

/**
 * What the engine says a source makes ("{G}{G}", "{Any}", "{2}"), with the
 * board's replacements already applied — a doubler, a Caged Sun. Null when
 * the option doesn't carry one, and the printed ability is all there is.
 */
export function parseMade(produces: string | undefined): Produced | null {
  if (!produces) return null;
  const out: Produced = { colours: [], colorless: 0, any: 0 };
  let any = false;
  for (const m of produces.matchAll(/\{([^{}]+)\}/g)) {
    any = true;
    const sym = m[1].toUpperCase();
    if (COLOURS.has(sym)) out.colours.push(sym);
    else if (sym === "C") out.colorless += 1;
    // "{2}" from a source that makes that much generic, "{Any}" from one that
    // makes a colour of your choosing: both pay any pip but a coloured one.
    else if (/^\d+$/.test(sym)) out.any += Number(sym);
    else out.any += 1;
  }
  return any ? out : null;
}

export interface Tally {
  /** Mana the selection makes, and mana the cost asks for. */
  made: number;
  owed: number;
  /** The selection covers the cost, colours included (best effort). */
  covered: boolean;
  /** A coloured pip nothing selected can make, e.g. "G". */
  missing: string | null;
  /** Pips still unpaid by the selection (0 when covered). */
  short: number;
}

const POOL_COLOURS: Record<string, string> = { white: "W", blue: "U", black: "B", red: "R", green: "G" };

/**
 * What one option of a mana prompt adds to the payment: floating mana by its
 * colour (the chip's label, "Red"), a source by what the engine says tapping
 * it adds, and only failing that by its rules text — a doubler on the board
 * is in the first and can never be in the second (report 3b9a9dfa92).
 */
export function producedOf(o: { label: string; produces?: string; detail?: string; pool?: unknown } | undefined): Produced {
  if (!o) return { colours: [], colorless: 0, any: 1 };
  if (o.pool) {
    const colour = POOL_COLOURS[o.label.trim().toLowerCase()];
    if (colour) return { colours: [colour], colorless: 0, any: 0 };
    if (/colou?rless/i.test(o.label)) return { colours: [], colorless: 1, any: 0 };
    return { colours: [], colorless: 0, any: 1 };
  }
  return parseMade(o.produces) ?? parseProduced(o.detail);
}

/** Does the selection pay the cost? Coloured pips first (exact colour, then any-colour), then {C}, then generic from what is left. */
export function tally(cost: Cost | null, sources: Produced[]): Tally {
  const pool = { colours: [] as string[], colorless: 0, any: 0 };
  for (const s of sources) {
    pool.colours.push(...s.colours);
    pool.colorless += s.colorless;
    pool.any += s.any;
  }
  const made = pool.colours.length + pool.colorless + pool.any;
  if (!cost) return { made, owed: 0, covered: sources.length > 0, missing: null, short: sources.length > 0 ? 0 : 1 };
  const owed = cost.generic + cost.colours.length + cost.colorless + cost.other;
  let missing: string | null = null;
  for (const c of cost.colours) {
    const at = pool.colours.indexOf(c);
    if (at >= 0) pool.colours.splice(at, 1);
    else if (pool.any > 0) pool.any -= 1;
    else if (!missing) missing = c;
  }
  let short = missing ? 1 : 0;
  for (let i = 0; i < cost.colorless; i++) {
    if (pool.colorless > 0) pool.colorless -= 1;
    else short += 1;
  }
  const left = pool.colours.length + pool.colorless + pool.any;
  short += Math.max(0, cost.generic + cost.other - left);
  return { made, owed, covered: short === 0 && !missing, missing, short };
}
