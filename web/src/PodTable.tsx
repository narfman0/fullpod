import { useEffect, useState } from "react";
import { getStatus, listDecks, listPrecons, people as peopleApi, tables, useTable } from "./api";
import { DeckList } from "./DeckList";
import { ShareButton } from "./share";
import { TableRulesPicker } from "./TableRules";
import type { SeatChoice } from "./NewGame";
import type { DeckSummary, Features, Person, Precon, TableView } from "./types";

/** The table (pod) screen: code to share, seats, your deck + ready, host controls. */
export function PodTable({
  code,
  features,
  playerName,
  onPlay,
  onClose,
}: {
  code: string;
  features: Features;
  playerName: string;
  onPlay: (gameId: string, deckId?: string) => void;
  onClose: () => void;
}) {
  const { table, error } = useTable(code);
  // Null until the first response (#85): the deck picker says "loading", not "Precons · 0".
  const [decks, setDecks] = useState<DeckSummary[] | null>(null);
  const [precons, setPrecons] = useState<Precon[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [joinError, setJoinError] = useState<string | null>(null);
  // The deck the next AI seat plays: a random precon, or one of the host's own
  // decks (`docs/ai-opponents.md` "Your own deck as the opponent's").
  const [aiDeck, setAiDeck] = useState("");
  const aiDeckSpec = aiDeck ? { kind: "deck", deck_id: aiDeck } : undefined;
  const [warming, setWarming] = useState(false);
  useEffect(() => {
    if (busy !== "start") return;
    const check = () => getStatus().then((s) => setWarming(s.engine === "warming")).catch(() => {});
    void check();
    const t = setInterval(check, 4000);
    return () => {
      clearInterval(t);
      setWarming(false);
    };
  }, [busy]);

  useEffect(() => {
    listDecks().then(setDecks).catch(() => {});
    listPrecons().then(setPrecons).catch(() => {});
  }, []);

  const me = table?.seats.find((s) => s.you) ?? null;
  const myDeckId = me?.deck?.kind === "deck" ? me.deck.deck_id : undefined;
  // The seat's choice as the list shows it (a seat with no deck yet plays a random precon).
  const mySeatChoice: SeatChoice | undefined = !me
    ? undefined
    : me.deck?.kind === "deck" && me.deck.deck_id
      ? { kind: "deck", deck_id: me.deck.deck_id, name: "" }
      : me.deck?.kind === "precon" && me.deck.precon_id
        ? { kind: "precon", precon_id: me.deck.precon_id, name: "" }
        : { kind: "random" };

  // Not seated yet (opened a shared link): join with the lobby name.
  useEffect(() => {
    if (!table || me || table.status !== "open" || busy) return;
    setBusy("join");
    tables
      .join(code, playerName)
      .catch((e) => setJoinError(String(e)))
      .finally(() => setBusy(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table?.table_id, me?.seat]);

  // The host started the game: seated people go to the board; someone who
  // opened the code late may watch (read-only) instead of being bounced.
  useEffect(() => {
    if (table?.status !== "playing" || !table.game_id) return;
    if (me) onPlay(table.game_id, myDeckId);
    else tables.watch(code).then((w) => onPlay(w.game_id)).catch((e) => setJoinError(String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table?.status, table?.game_id]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [invited, setInvited] = useState<string | null>(null);
  // The host's people: who they follow, then who they have played with.
  const [known, setKnown] = useState<Person[]>([]);
  const hosting = table?.you_are_host ?? false;
  useEffect(() => {
    if (!hosting) return;
    peopleApi
      .list()
      .then((p) => setKnown([...p.following, ...p.played_with.filter((w) => !p.following.some((f) => f.user_id === w.user_id))]))
      .catch(() => {});
  }, [hosting]);

  const act = async (what: string, fn: () => Promise<TableView | unknown>) => {
    setBusy(what);
    setJoinError(null);
    try {
      await fn();
    } catch (e) {
      setJoinError(String(e));
    } finally {
      setBusy(null);
    }
  };

  const shareUrl = `${location.origin}/#t/${code}`;

  if (error) return <main className="lobby"><p className="gen-error">{error}</p><button onClick={onClose}>← Lobby</button></main>;
  if (!table) return <main className="lobby"><p className="muted">Loading table…</p></main>;

  const humans = table.seats.filter((s) => s.kind === "human");
  const full = table.seats.length >= table.size;

  return (
    <main className="lobby pod">
      <div className="lobby-head">
        <button className="link" onClick={onClose}>← Lobby</button>
        <h1>Table <span className="pod-code">{table.code}</span></h1>
        <p className="muted">
          Friends join with the code (Play → Join a table) or this link.{" "}
          <ShareButton url={shareUrl} title="Copy this table's link" />
        </p>
        <p className="muted pod-visibility">
          <span className="badge">{table.visibility}</span>
          {table.visibility === "private" ? "Only the players can see this game." : "Anyone signed in with the code can watch."}{" "}
          {table.you_are_host && table.status !== "done" && (
            <button className="link" disabled={busy !== null} onClick={() => act("visibility", () => tables.setVisibility(code, table.visibility === "private" ? "public" : "private"))}>
              {table.visibility === "private" ? "make public" : "make private"}
            </button>
          )}
        </p>
      </div>

      {table.status === "open" && (
        <>
          <h2 className="decks-title">Rules{!table.you_are_host && <span className="muted"> · the host's choice</span>}</h2>
          <TableRulesPicker rules={table.rules} chat cpu={table.seats.some((s) => s.kind === "cpu")} disabled={busy !== null} onChange={table.you_are_host ? (r) => act("rules", () => tables.setRules(code, r)) : undefined} />
        </>
      )}

      {table.status === "open" && table.you_are_host && (
        <form
          className="pod-invite"
          onSubmit={(e) => {
            e.preventDefault();
            const email = inviteEmail.trim();
            if (!email) return;
            void act("invite", async () => {
              await tables.invite(code, email);
              setInvited(email);
              setInviteEmail("");
            });
          }}
        >
          <input type="email" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} placeholder="Invite by email — they get a sign-in link to this table" />
          <button type="submit" disabled={busy === "invite" || !inviteEmail.trim()}>Invite</button>
          {invited && <span className="muted"> Sent to {invited}.</span>}
        </form>
      )}

      {table.status === "open" && table.you_are_host && known.length > 0 && (
        <div className="pod-people">
          <span className="muted">Invite someone you know — the table shows on their Play tab:</span>
          {known.map((p) => {
            const asked = table.invited.some((i) => i.user_id === p.user_id);
            return (
              <button
                key={p.user_id}
                className={asked ? "on" : ""}
                disabled={busy !== null || (full && !asked)}
                title={asked ? `Withdraw ${p.name}'s invitation` : `Invite ${p.name}`}
                onClick={() => act("invite-person", () => (asked ? tables.uninvitePerson(code, p.user_id) : tables.invitePerson(code, p.user_id)))}
              >
                {p.name}
                {asked ? " · invited ×" : ""}
              </button>
            );
          })}
        </div>
      )}

      {table.status === "open" && (
        <div className="pod-qr">
          <img src={`/api/tables/${encodeURIComponent(code)}/qr.svg`} alt={`QR code for table ${table.code}`} width={160} height={160} />
          <span className="muted">Scan to join</span>
        </div>
      )}
      {joinError && <div className="gen-error">{joinError}</div>}
      {table.status === "starting" && <div className="engine-pill">Starting the game…</div>}

      <h2 className="decks-title">Seats · {table.seats.length} of {table.size}</h2>
      <ul className="recent-games">
        {table.seats.map((s) => (
          <li key={s.seat} className={`recent-game seat-row ${s.you ? "seat-you" : ""}`}>
            <div className="recent-main">
              <div className="recent-seats">
                {s.name}
                {s.is_host && <span className="badge">host</span>}
                {s.you && <span className="badge badge-live">you</span>}
                {s.kind === "cpu" && <span className="badge" title="XMage's built-in computer player">Standard AI</span>}
                {s.kind === "ai" && <span className="badge" title="A language model (Claude Haiku) plays this seat, following a gameplan for its deck">LLM pilot</span>}
              </div>
              <div className="recent-meta muted">
                {s.deck_label ?? (s.kind === "human" ? "no deck yet" : "random precon")}
                {s.kind === "human" ? (s.ready ? " · ready ✓" : " · not ready") : ""}
              </div>
            </div>
            {table.you_are_host && s.kind !== "human" && table.status === "open" && (
              <button className="x" title="Remove this seat" onClick={() => act("rm", () => tables.removeSeat(code, s.seat))}>×</button>
            )}
          </li>
        ))}
        {Array.from({ length: Math.max(0, table.size - table.seats.length) }).map((_, i) => (
          <li key={`empty-${i}`} className="recent-game seat-row seat-empty muted">open seat</li>
        ))}
      </ul>

      {me && table.status === "open" && (
        <>
          <h2 className="decks-title">Decks</h2>
          <DeckList
            decks={decks}
            precons={precons}
            selected={mySeatChoice}
            onPick={(c) => act("deck", () => tables.seat(code, c.kind === "deck" ? { kind: "deck", deck_id: c.deck_id } : c.kind === "precon" ? { kind: "precon", precon_id: c.precon_id } : { kind: "random" }, playerName))}
          />
          <div className="lobby-actions">
            <button className={me.ready ? "" : "primary"} disabled={busy !== null} onClick={() => act("ready", () => tables.ready(code, !me.ready))}>
              {me.ready ? "Not ready" : "I'm ready"}
            </button>
            <button className="ghost" disabled={busy !== null} onClick={() => act("leave", async () => { await tables.leave(code); onClose(); })}>
              Leave table
            </button>
          </div>
        </>
      )}

      {table.you_are_host && table.status === "open" && (
        <>
          <h2 className="decks-title">Host</h2>
          <div className="lobby-actions">
            <span className="muted">Seats:</span>
            {[2, 3, 4].map((n) => (
              <button key={n} className={table.size === n ? "on" : ""} disabled={n < table.seats.length} onClick={() => act("size", () => tables.resize(code, n))}>
                {n}
              </button>
            ))}
          </div>
          <div className="lobby-actions">
            {decks && decks.length > 0 && (

              <label className="muted">
                AI deck:{" "}
                <select value={aiDeck} onChange={(e) => setAiDeck(e.target.value)} aria-label="The deck the next AI seat plays">
                  <option value="">Random precon</option>
                  {decks.map((d) => (
                    <option key={d.deck_id} value={d.deck_id}>{d.name} (yours)</option>
                  ))}
                </select>
              </label>
            )}
            <button disabled={full || busy !== null} title="XMage's built-in computer player — free and instant" onClick={() => act("ai", () => tables.addAI(code, true, aiDeckSpec))}>+ Standard AI seat</button>
            {(features.llm || features.llmLocked) && (
              <button
                disabled={full || busy !== null || !!features.llmLocked}
                title={features.llmLocked ? "A language model plays this seat — needs credit or a paid plan, see Plans on your account" : "A language model (Claude Haiku) plays this seat: it picks among the legal moves and follows a gameplan written for its deck — slower, and costs API tokens"}
                onClick={() => act("ai", () => tables.addAI(code, false, aiDeckSpec))}
              >
                + LLM pilot seat{features.llmLocked ? " 🔒" : ""}
              </button>
            )}
          </div>
          <div className="lobby-actions">
            <button className="primary" disabled={table.can_start !== null || busy !== null} title={table.can_start ?? "Start the game"} onClick={() => act("start", () => tables.start(code))}>
              {busy === "start" ? (warming ? "Warming up the engine… starting automatically" : "Starting…") : "Start game"}
            </button>
            {table.can_start && <span className="muted">{table.can_start}</span>}
          </div>
          {humans.length < 2 && table.seats.length < 2 && <p className="muted">Waiting for a friend to join, or add an AI seat.</p>}
        </>
      )}
      {!table.you_are_host && table.status === "open" && me?.ready && <p className="muted">Ready. Waiting for the host to start…</p>}
    </main>
  );
}
