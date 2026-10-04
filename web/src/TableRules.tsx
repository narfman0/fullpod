import type { GameEvent, TableRules } from "./types";

/** The default table rules: London with one free mulligan, the host choosing
 *  who goes first, the table's chat on, and Quick CPUs. */
export const DEFAULT_RULES: TableRules = { free_mulligans: 1, starting_player: "host", chat: true, cpu_speed: "quick" };

export const STARTING_PLAYER: { id: TableRules["starting_player"]; label: string; hint: string }[] = [
  { id: "host", label: "Host chooses", hint: "The host is asked who goes first (the engine's way)" },
  { id: "toss", label: "Coin toss", hint: "A coin toss picks who chooses" },
  { id: "roll", label: "Roll-off", hint: "Everyone rolls a d20, highest goes first, ties re-roll — the rolls are in the log" },
  { id: "random", label: "Random", hint: "A random seat goes first, no prompt" },
];

/** How long each XMage-AI think may run (docs/ai-opponents.md "CPU speed"):
 *  a speed, not a difficulty — the server's `seats.CPU_SPEEDS`. */
export const CPU_SPEEDS: { id: TableRules["cpu_speed"]; label: string; secs: number }[] = [
  { id: "quick", label: "Quick", secs: 2 },
  { id: "normal", label: "Normal", secs: 4 },
  { id: "patient", label: "Patient", secs: 8 },
];

export function cpuSpeedHint(id: TableRules["cpu_speed"]): string {
  const s = CPU_SPEEDS.find((o) => o.id === id) ?? CPU_SPEEDS[0];
  return `The standard AI thinks at most ${s.secs} s a decision${id === "quick" ? " — the shortest waits" : " — longer waits, sometimes a better line"}`;
}

/** The table's CPU speed as the record says now: `game.created.rules`, then
 *  each `rules.changed` over it (the host changed it mid-game). */
export function cpuSpeedOf(events: GameEvent[]): TableRules["cpu_speed"] {
  let v: TableRules["cpu_speed"] = "quick";
  for (const e of events) {
    const s = e.type === "game.created" ? (e.data.rules as Partial<TableRules> | undefined)?.cpu_speed : e.type === "rules.changed" ? (e.data.cpu_speed as TableRules["cpu_speed"] | undefined) : undefined;
    if (s && CPU_SPEEDS.some((o) => o.id === s)) v = s;
  }
  return v;
}

/** One line for a header or a seat: what differs from the rulebook, or "" for the plain rules. */
export function rulesLabel(r: Partial<TableRules> | undefined): string {
  const parts: string[] = [];
  if ((r?.free_mulligans ?? 0) > 0) parts.push(`${r!.free_mulligans} free mulligan`);
  const s = r?.starting_player ?? "host";
  if (s !== "host") parts.push(STARTING_PLAYER.find((o) => o.id === s)?.label.toLowerCase() ?? s);
  if (r?.chat === false) parts.push("no chat");
  return parts.join(" · ");
}

/**
 * The table's rules, the same control in the new-game wizard and on the pod
 * table: the London mulligan's free count, who goes first, where there are
 * other people to talk to (`chat`) the table's chat, and where there is an
 * XMage-AI seat (`cpu`) how long it thinks (docs/game-runtime.md "Table
 * rules"). Read-only when `onChange` is absent (a guest at a table sees the
 * host's choice).
 */
export function TableRulesPicker({ rules, onChange, disabled, chat, cpu }: { rules: TableRules; onChange?: (r: TableRules) => void; disabled?: boolean; chat?: boolean; cpu?: boolean }) {
  const ro = !onChange || disabled;
  return (
    <div className="table-rules">
      <div className="opp-count">
        <span className="muted">Mulligans</span>
        <button className={rules.free_mulligans === 0 ? "on" : ""} disabled={ro} title="London: draw seven, bottom one per mulligan taken" onClick={() => onChange?.({ ...rules, free_mulligans: 0 })}>
          London
        </button>
        <button className={rules.free_mulligans === 1 ? "on" : ""} disabled={ro} title="London, and the first mulligan is free — the common multiplayer table rule" onClick={() => onChange?.({ ...rules, free_mulligans: 1 })}>
          One free
        </button>
      </div>
      <div className="opp-count">
        <span className="muted">Who goes first</span>
        {STARTING_PLAYER.map((o) => (
          <button key={o.id} className={rules.starting_player === o.id ? "on" : ""} disabled={ro} title={o.hint} onClick={() => onChange?.({ ...rules, starting_player: o.id })}>
            {o.label}
          </button>
        ))}
      </div>
      {chat && (
        <div className="opp-count">
          <span className="muted">Chat</span>
          <button className={rules.chat ? "on" : ""} disabled={ro} title="The people at this table can talk to each other; spectators read it" onClick={() => onChange?.({ ...rules, chat: true })}>
            On
          </button>
          <button className={rules.chat ? "" : "on"} disabled={ro} title="No chat at this table — nobody can send a message, and no panel is shown" onClick={() => onChange?.({ ...rules, chat: false })}>
            Off
          </button>
        </div>
      )}
      {cpu && (
        <div className="opp-count">
          <span className="muted">CPU speed</span>
          {CPU_SPEEDS.map((o) => (
            <button key={o.id} className={(rules.cpu_speed ?? "quick") === o.id ? "on" : ""} disabled={ro} title={`${cpuSpeedHint(o.id)}. The host can change it during the game.`} onClick={() => onChange?.({ ...rules, cpu_speed: o.id })}>
              {o.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
