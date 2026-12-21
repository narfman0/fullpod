import { useEffect, useState, type ReactNode } from "react";
import { people as api } from "./api";
import type { GameSummary, Me, People as PeopleView, Person, PersonGames } from "./types";

/**
 * The People tab (docs/share-replays.md): who you follow, the people you have
 * sat at a table with, a name search, and one person's history with their
 * replays. Following is a bookmark — no approval, nothing changes for them.
 */

/** The seat a person sat in, for a replay from their point of view. */
export function seatOf(g: GameSummary, userId: string): string | undefined {
  return Object.entries(g.seat_people ?? {}).find(([, who]) => who === userId)?.[0];
}

export function People({
  me,
  renderGames,
}: {
  me: Me | null;
  /** The lobby's game list, with each replay opening from `personId`'s seat. */
  renderGames: (games: GameSummary[], personId: string) => ReactNode;
}) {
  const [view, setView] = useState<PeopleView | null>(null);
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Person[] | null>(null);
  const [open, setOpen] = useState<PersonGames | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = () => api.list().then(setView).catch((e) => setError(String(e)));
  useEffect(() => {
    void refresh();
  }, []);
  useEffect(() => {
    const text = query.trim();
    if (text.length < 2) {
      setFound(null);
      return;
    }
    const t = setTimeout(() => api.search(text).then(setFound).catch((e) => setError(String(e))), 250);
    return () => clearTimeout(t);
  }, [query]);

  const toggle = async (p: Person) => {
    try {
      await (p.following ? api.unfollow(p.user_id) : api.follow(p.user_id));
      await refresh();
      if (found) setFound(found.map((f) => (f.user_id === p.user_id ? { ...f, following: !p.following } : f)));
      if (open?.user.user_id === p.user_id) setOpen({ ...open, user: { ...open.user, following: !p.following } });
    } catch (e) {
      setError(String(e));
    }
  };
  const show = async (p: Person) => {
    try {
      setOpen(await api.games(p.user_id));
    } catch (e) {
      setError(String(e));
    }
  };

  const row = (p: Person) => (
    <li key={p.user_id} className="recent-game admin-row">
      <div>
        <button className="link person-name" onClick={() => void show(p)}>{p.name}</button>
        {p.history_visibility === "private" && <span className="badge" title="Their history is private: only games you sat at together are listed">private</span>}
      </div>
      <div className="recent-actions">
        <button className={p.following ? "link" : "primary"} onClick={() => void toggle(p)}>
          {p.following ? "Unfollow" : "Follow"}
        </button>
      </div>
    </li>
  );

  return (
    <section className="tab-panel" role="tabpanel">
      <h2 className="decks-title">People</h2>
      {error && <p className="gen-error">{error}</p>}
      {me && !me.name && (
        <p className="muted">You have no display name yet, so nobody can find you by name. Pick one under Play → Your name.</p>
      )}
      <div className="sheet-actions">
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find someone by name" aria-label="Find people" />
      </div>
      {found && (found.length === 0 ? <p className="muted">Nobody by that name.</p> : <ul className="recent-games">{found.map(row)}</ul>)}

      {open && (
        <>
          <h3>
            {open.user.name}
            <button className="link" onClick={() => setOpen(null)}> close</button>
          </h3>
          {open.visibility === "private" && open.user.user_id !== me?.user_id && (
            <p className="muted">Their history is private — only games you sat at together are listed.</p>
          )}
          {open.games.length === 0 ? <p className="muted">Nothing to show.</p> : renderGames(open.games, open.user.user_id)}
        </>
      )}

      <h3>Following</h3>
      {view === null ? (
        <p className="muted">Loading…</p>
      ) : view.following.length === 0 ? (
        <p className="muted">Nobody yet. Follow someone to keep their games a tap away; their history is public unless they say otherwise.</p>
      ) : (
        <ul className="recent-games">{view.following.map(row)}</ul>
      )}
      {view && view.played_with.filter((p) => !p.following).length > 0 && (
        <>
          <h3>Played with</h3>
          <ul className="recent-games">{view.played_with.filter((p) => !p.following).map(row)}</ul>
        </>
      )}
    </section>
  );
}
