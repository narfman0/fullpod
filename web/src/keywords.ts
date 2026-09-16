import type { BoardCard } from "./types";

/** Evergreen keywords worth surfacing on the board — the ones that explain
 *  "why can't I target/block/kill that?" plus the common combat ones. */
const KEYWORDS = [
  "flying",
  "first strike",
  "double strike",
  "deathtouch",
  "defender",
  "flash",
  "haste",
  "hexproof",
  "indestructible",
  "lifelink",
  "menace",
  "protection",
  "reach",
  "shroud",
  "trample",
  "vigilance",
  "ward",
] as const;

/** Short chip labels for granted-keyword badges on mini cards. */
export const KEYWORD_ABBR: Record<string, string> = {
  flying: "FLY",
  "first strike": "FS",
  "double strike": "DS",
  deathtouch: "DTH",
  defender: "DEF",
  flash: "FLS",
  haste: "HST",
  hexproof: "HEX",
  indestructible: "IND",
  lifelink: "LNK",
  menace: "MEN",
  protection: "PRO",
  reach: "RCH",
  shroud: "SHR",
  trample: "TRM",
  vigilance: "VIG",
  ward: "WRD",
};

/** Keywords present in rules text (lowercase word-boundary scan). */
export function keywordsIn(rules: string[] | string | undefined): Set<string> {
  const text = (Array.isArray(rules) ? rules.join("\n") : rules ?? "").toLowerCase();
  const out = new Set<string>();
  for (const kw of KEYWORDS) {
    if (new RegExp(`(^|[^a-z])${kw}([^a-z]|$)`).test(text)) out.add(kw);
  }
  return out;
}

/** Keywords the permanent has now but its printed text doesn't (equipment,
 *  auras, anthems, stolen hexproof…). Only meaningful when the engine flagged
 *  the permanent `modified`; battlefield `rules` are the current text. */
export function grantedKeywords(card: BoardCard, printedText?: string): string[] {
  if (!card.modified || !card.rules?.length) return [];
  const printed = keywordsIn(printedText);
  return [...keywordsIn(card.rules)].filter((k) => !printed.has(k));
}
