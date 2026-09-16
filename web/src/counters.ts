/**
 * Counter presentation, shared by the board badge, the seat header and the
 * card sheet so they can't drift apart.
 *
 * Two different things are called "counters" and they live in different
 * places: counters *on a permanent* (+1/+1, charge, stun) come through
 * `BoardCard.counters`, while counters *on a player* (experience, poison,
 * energy) come through `BoardPlayer.counters`. Meren's experience is the
 * second kind, which is why it never appeared on the card.
 */

export type CounterTone = "good" | "bad" | "neutral";

const TONES: Record<string, CounterTone> = {
  "+1/+1": "good",
  experience: "good",
  "-1/-1": "bad",
  poison: "bad",
  infect: "bad",
  stun: "bad",
};

/** Short labels for the counters a player accumulates, shown next to life. */
const PLAYER_ABBR: Record<string, string> = {
  experience: "XP",
  poison: "☠",
  energy: "⚡",
};

const key = (name: string) => name.trim().toLowerCase();

export function counterTone(name: string): CounterTone {
  return TONES[key(name)] ?? "neutral";
}

export function playerCounterLabel(name: string): string {
  return PLAYER_ABBR[key(name)] ?? name;
}

/** `{"+1/+1": 3, stun: 1}` -> `[["+1/+1", 3], ["stun", 1]]`, biggest first. */
export function counterList(counters?: Record<string, number>): [string, number][] {
  return Object.entries(counters ?? {})
    .filter(([, v]) => v !== 0)
    .sort((a, b) => b[1] - a[1]);
}

/** "3 +1/+1, 1 stun" — the full breakdown, for titles and the sheet. */
export function describeCounters(counters?: Record<string, number>): string {
  return counterList(counters)
    .map(([name, n]) => `${n} ${name}`)
    .join(", ");
}

/**
 * What the small badge on a card shows. Deliberately NOT the sum across
 * types: three +1/+1 and two -1/-1 is not "5". Show the largest stack and
 * flag that there are others; the title carries the breakdown.
 */
export function badgeCounter(counters?: Record<string, number>): { n: number; tone: CounterTone; more: boolean } | null {
  const list = counterList(counters);
  if (!list.length) return null;
  const [name, n] = list[0];
  return { n, tone: counterTone(name), more: list.length > 1 };
}
