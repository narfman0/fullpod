import type { TableRules } from "./types";

/** The default table rules: London with one free mulligan, the host choosing
 *  who goes first, and the table's chat on. */
export const DEFAULT_RULES: TableRules = { free_mulligans: 1, starting_player: "host", chat: true };

export const STARTING_PLAYER: { id: TableRules["starting_player"]; label: string; hint: string }[] = [
  { id: "host", label: "Host chooses", hint: "The host is asked who goes first (the engine's way)" },
  { id: "toss", label: "Coin toss", hint: "A coin toss picks who chooses" },
  { id: "roll", label: "Roll-off", hint: "Everyone rolls a d20, highest goes first, ties re-roll — the rolls are in the log" },
  { id: "random", label: "Random", hint: "A random seat goes first, no prompt" },
];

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
 * table: the London mulligan's free count, who goes first, and — where there
 * are other people to talk to (`chat`) — the table's chat
 * (docs/game-runtime.md "Table rules"). Read-only when `onChange` is absent
 * (a guest at a table sees the host's choice).
 */
export function TableRulesPicker({ rules, onChange, disabled, chat }: { rules: TableRules; onChange?: (r: TableRules) => void; disabled?: boolean; chat?: boolean }) {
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
    </div>
  );
}
