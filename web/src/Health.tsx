import { useEffect, useState } from "react";
import { admin, reports as reportApi } from "./api";
import { Loading } from "./Loading";
import type { CardCoverage, HealthView, MetricsView, ProblemReport } from "./types";

/** Owner-only, at the top of Admin: is the box healthy, what is running, is
 * anything stuck, and which recent games went wrong (docs/app-health.md).
 * Health refreshes every 10 s; metrics and reports every minute. */
const CATEGORY_LABEL: Record<string, string> = { rules: "Rules", ui: "UI", opponent: "Opponent", stuck: "Stuck", idea: "Idea" };

/** The card data's snapshot date, flagged once it is over 30 days old: the data
 *  image is published weekly by a workflow that never touches a deploy, so a
 *  quietly red week shows up here and nowhere else (docs/derived-data.md). */
function cardDataAge(cards: { source_modified: string | null; built_at: string | null }): string {
  const date = (cards.source_modified ?? cards.built_at ?? "").slice(0, 10);
  if (!date) return "?";
  const days = Math.floor((Date.now() - new Date(date).getTime()) / 86400000);
  return days > 30 ? `${date} (stale: ${days} days old)` : date;
}

/** How far the engine card list and the card index are apart: cards XMage
 *  implements that the index can resolve, of all it implements. The image
 *  build fails on any miss outside XMage's own unofficial and Arena-only sets
 *  and sets that are not out yet (`preprocess.py coverage`), so this is the
 *  pair moving together — next to the pin and the snapshot date that produced
 *  it (docs/derived-data.md). */
function coverageTitle(c: CardCoverage): string {
  return (
    `${c.resolved.toLocaleString()} of the ${c.implemented.toLocaleString()} cards the engine implements resolve in the card index; ` +
    `${c.off_scryfall.toLocaleString()} more are in XMage's own or Arena-only sets, which Scryfall's bulk doesn't carry. ` +
    (c.unreleased ? `${c.unreleased.toLocaleString()} more wait for a set that is not out yet. ` : "") +
    `Checked ${c.checked_at.slice(0, 10)}.`
  );
}

export function Health({ onReplay }: { onReplay?: (gameId: string) => void }) {
  const [health, setHealth] = useState<HealthView | null>(null);
  const [metrics, setMetrics] = useState<MetricsView | null>(null);
  const [reports, setReports] = useState<ProblemReport[] | null>(null); // null until the first response (#85)
  const [error, setError] = useState<string | null>(null);
  const [openReport, setOpenReport] = useState<{ id: string; text: string } | null>(null);
  const [showErrors, setShowErrors] = useState(false);

  useEffect(() => {
    const fast = () => admin.health().then(setHealth).catch((e) => setError(String(e)));
    const slow = () =>
      Promise.all([admin.metrics(14).then(setMetrics), admin.reports().then(setReports)]).catch((e) => setError(String(e)));
    void fast();
    void slow();
    const a = setInterval(fast, 10000);
    const b = setInterval(slow, 60000);
    return () => {
      clearInterval(a);
      clearInterval(b);
    };
  }, []);

  const [noteDraft, setNoteDraft] = useState<Record<string, string>>({});
  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      setReports(await admin.reports());
    } catch (e) {
      setError(String(e));
    }
  };
  const showReport = async (r: ProblemReport) => {
    if (openReport?.id === r.id) {
      setOpenReport(null);
      return;
    }
    const full = await admin.report(r.id);
    setOpenReport({ id: r.id, text: JSON.stringify({ pending: full.pending, console: full.console, provenance: full.provenance, events: full.events }, null, 1) });
  };

  if (!health) return <p className="muted">{error ?? "Loading health…"}</p>;
  const eng = health.engine;
  const coverage = health.version?.data?.engine_cards?.coverage;
  const gb = (n: number | null) => (n === null ? "—" : `${(n / (1 << 30)).toFixed(1)} GB`);

  return (
    <>
      {error && <div className="gen-error">{error}</div>}
      {health.alerts.length > 0 && (
        <ul className="health-alerts">
          {health.alerts.map((a) => (
            <li key={a.key} className={`engine-pill ${a.level === "error" ? "engine-down" : ""}`}>{a.text}</li>
          ))}
        </ul>
      )}

      <h2 className="decks-title">
        Now
        {health.version && (
          <span className="muted health-version" title="What is deployed: commit · engine pin. dirty = deployed by hand from an unclean tree, so the box is not any commit.">
            {" "}· build <code>{health.version.sha.slice(0, 12)}</code>
            {health.version.dirty && <span className="health-dirty"> dirty</span>} · engine <code>{health.version.engine_pin.slice(0, 12)}</code>
            {health.version.data?.cards ? ` · card data ${cardDataAge(health.version.data.cards)}` : " · cards: no manifest"}
            {coverage && (
              <span title={coverageTitle(coverage)}>
                {" · cards "}
                {coverage.resolved.toLocaleString()}/{coverage.implemented.toLocaleString()}
              </span>
            )}
          </span>
        )}
      </h2>
      <div className="health-grid">
        <div className={`health-card ${eng.state === "down" ? "bad" : eng.state === "ready" ? "good" : ""}`}>
          <div className="health-k">Engine</div>
          <div className="health-v">{eng.state}</div>
          <div className="recent-meta muted">
            {eng.pid ? `pid ${eng.pid} · ` : ""}
            {eng.uptime_s != null ? `up ${fmtAge(eng.uptime_s)}` : "not running"}
            {eng.restarts ? ` · restarted ${eng.restarts}×` : ""}
            {eng.heap?.seat ? ` · heap ${eng.heap.seat}` : ""}
            {eng.pin ? ` · engine ${eng.pin.slice(0, 10)}` : ""}
          </div>
          {eng.games != null && (
            <div className={`recent-meta ${eng.orphans ? "health-bad" : "muted"}`} title="Games the JVM still holds against the games the app knows about; more on the engine means games nobody is playing were left there.">
              {eng.games} game(s) on the engine · {eng.games_known ?? 0} known
              {eng.orphans ? ` · ${eng.orphans} orphaned` : ""}
            </div>
          )}
        </div>
        <div className={`health-card ${health.disk.low ? "bad" : "good"}`}>
          <div className="health-k">Disk</div>
          <div className="health-v">{gb(health.disk.free_bytes)} free</div>
          <div className="recent-meta muted">of {gb(health.disk.total_bytes)}</div>
        </div>
        <div className={`health-card ${health.errors_10m >= 5 ? "warn" : ""}`}>
          <div className="health-k">Server errors</div>
          <div className="health-v">{health.errors_10m} <span className="muted">/ 10 min</span></div>
          <div className="recent-meta muted">
            {health.usage.today_usd != null ? `today $${health.usage.today_usd.toFixed(2)}` : "LLM off"}
            {health.usage.by_provider
              ? Object.entries(health.usage.by_provider).map(([p, v]) => ` · ${p} $${v.toFixed(2)}`).join("")
              : ""}
          </div>
        </div>
      </div>

      <h2 className="decks-title">Running games · {health.games.length}</h2>
      {health.games.length === 0 && <p className="muted">Nothing running.</p>}
      {health.games.length > 0 && (
        <div className="table-scroll">
          <table className="admin-table">
            <thead>
              <tr><th>game</th><th>seats</th><th>turn</th><th>age</th><th>quiet</th><th>waiting on</th><th>pilots</th><th>errors</th><th>$</th></tr>
            </thead>
            <tbody>
              {health.games.map((g) => (
                <tr key={g.game_id} className={g.stuck ? "health-stuck" : ""}>
                  <td><code>{g.game_id}</code>{g.stuck && <span className="badge badge-lost">stuck</span>}{!g.running && <span className="badge">ended</span>}</td>
                  <td>{Object.entries(g.seats).map(([s, l]) => `${l}${g.connected[s] ? " ●" : g.human_seats.includes(s) ? " ○" : ""}`).join(", ")}</td>
                  <td>{g.turn}</td>
                  <td>{fmtAge(g.age_s)}</td>
                  <td>{g.last_event_age_s == null ? "—" : fmtAge(g.last_event_age_s)}</td>
                  <td>{g.waiting_on.join(", ") || <span className="muted">engine</span>}</td>
                  <td>
                    {g.pilots && Object.keys(g.pilots).length > 0
                      ? Object.values(g.pilots).map((p) => `${p.label}: ${p.llm_calls} calls${p.llm_errors ? `, ${p.llm_errors} err` : ""}${p.gave_up ? ", gave up" : ""}`).join(" · ")
                      : <span className="muted">{g.cpu_seats?.length ? "CPU" : "—"}</span>}
                  </td>
                  <td>{g.errors}</td>
                  <td>{g.usd ? `$${g.usd.toFixed(2)}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2 className="decks-title">Last 14 days{metrics ? ` · ${metrics.games} games` : ""}</h2>
      {metrics && metrics.days.length === 0 && <p className="muted">No games in the window.</p>}
      {metrics && metrics.days.length > 0 && (
        <div className="table-scroll">
          <table className="admin-table">
            <thead>
              <tr><th>day</th><th>started</th><th>finished</th><th>aborted</th><th>interrupted</th><th>stuck</th><th>resumed</th><th>TTFD med / p90</th><th>LLM err</th><th>invalid</th><th title="The model round trip">latency</th><th title="What the engine waited for per decision, a routine answer with no model call included">decision</th><th>$ / game</th></tr>
            </thead>
            <tbody>
              {metrics.days.map((d) => (
                <tr key={d.date}>
                  <td>{d.date}</td>
                  <td>{d.started}</td>
                  <td>{d.finished}</td>
                  <td>{d.aborted}</td>
                  <td className={d.interrupted ? "health-bad" : ""}>{d.interrupted}</td>
                  <td className={d.stuck ? "health-bad" : ""}>{d.stuck}</td>
                  <td className={d.diverged ? "health-bad" : ""} title="From the saved board · by replaying the record">
                    {d.resumed}
                    {d.resumed ? ` (${d.resumed_snapshot} board · ${d.resumed_replay} replay)` : ""}
                    {d.resumed_cross_pin ? ` (${d.resumed_cross_pin} across an engine update, ${d.cross_pin_diverged} diverged)` : ""}
                    {d.diverged ? ` (${d.diverged} diverged)` : ""}
                  </td>
                  <td>{d.ttfd_median_s == null ? "—" : `${d.ttfd_median_s}s / ${d.ttfd_p90_s}s`}</td>
                  <td className={d.llm_errors ? "health-bad" : ""}>{d.llm_calls ? `${d.llm_errors} / ${d.llm_calls}` : "—"}</td>
                  <td>{d.invalid_rate == null ? "—" : `${(d.invalid_rate * 100).toFixed(1)}%`}</td>
                  <td>{d.latency_median_ms == null ? "—" : `${(d.latency_median_ms / 1000).toFixed(1)}s`}</td>
                  <td>{d.decision_median_ms == null ? "—" : `${(d.decision_median_ms / 1000).toFixed(1)}s`}</td>
                  <td>{d.usd_per_game == null ? "—" : `$${d.usd_per_game.toFixed(2)}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {metrics && Object.keys(metrics.by_model).length > 0 && (
        <ul className="recent-games">
          {Object.entries(metrics.by_model).map(([model, m]) => (
            <li key={model} className="recent-game admin-row">
              <span><code>{model}</code></span>
              <span className="recent-meta muted">
                {m.calls} calls · invalid-action rate {m.invalid_rate == null ? "—" : `${(m.invalid_rate * 100).toFixed(1)}%`} ({m.invalid}/{m.actions}) · median latency {m.latency_median_ms == null ? "—" : `${(m.latency_median_ms / 1000).toFixed(1)}s`} · median decision {m.decision_median_ms == null ? "—" : `${(m.decision_median_ms / 1000).toFixed(1)}s`}
              </span>
            </li>
          ))}
        </ul>
      )}

      {metrics && metrics.anomalies.length > 0 && (
        <>
          <h2 className="decks-title">Games that went wrong · {metrics.anomalies.length}</h2>
          <ul className="recent-games">
            {metrics.anomalies.map((g) => (
              <li key={g.game_id} className="recent-game admin-row">
                <div>
                  <div className="recent-seats"><code>{g.game_id}</code> · {g.seats.map((s) => s.label).join(" vs ")}</div>
                  <div className="recent-meta muted">{g.reasons.join(" · ")} · {g.turns} turns · {g.started ? new Date(g.started * 1000).toLocaleString() : ""}</div>
                </div>
                {onReplay && g.turns > 0 && !g.live && <button className="link" onClick={() => onReplay(g.game_id)}>Replay</button>}
              </li>
            ))}
          </ul>
        </>
      )}

      <h2 className="decks-title">Problem reports{reports ? ` · ${reports.length}` : ""}</h2>
      {reports === null && <Loading />}
      {reports?.length === 0 && <p className="muted">Nothing open. "Report a problem" on the board or in History captures the trace; closed reports don't show.</p>}
      <ul className="recent-games">
        {(reports ?? []).map((r) => {

          const step = r.step ?? {};
          const st = r.state ?? "new";
          const where = step.turn !== undefined ? `T${step.turn}${step.phase ? ` ${step.phase}` : ""}${step.kind ? ` · ${step.kind}` : ""}` : "";
          // Open the replay scrubbed to the reporter's step, from their seat.
          const link = r.game_id && step.event_seq !== undefined ? `#replay/${r.game_id}?at=${step.event_seq}${r.seat ? `&pov=${encodeURIComponent(r.seat)}` : ""}` : null;
          return (
            <li key={r.id} className="recent-game admin-flag admin-row report-row">
              <div>
                {/* The report as filed: never edited. */}
                <div className="recent-seats">
                  {r.category && <span className="badge">{CATEGORY_LABEL[r.category] ?? r.category}</span>}
                  {r.note || <span className="muted">(no note)</span>}
                </div>
                {r.expected && <div className="recent-why muted">Expected: {r.expected}</div>}
                <div className="recent-meta muted">
                  {r.game_id ? <code>{r.game_id}</code> : "no game"}{where ? ` · ${where}` : ""}{r.seat ? ` · seat ${r.seat}` : ""} · {r.reporter} · {new Date(r.ts * 1000).toLocaleString()} · {r.events} events
                  {r.cards?.length ? ` · ${r.cards.join(", ")}` : ""}
                  {r.labels?.length ? ` · ${r.labels.join(", ")}` : ""}
                  {r.external_ref ? <> · <a className="link" href={r.external_ref} target="_blank" rel="noreferrer">{r.external_ref}</a></> : null}
                </div>
                {/* What was done: the notes log, newest last, plus a line to add to it. */}
                <div className="report-done">
                  <div className="muted report-done-title">What was done</div>
                  {(r.notes ?? []).length === 0 && <div className="muted">Nothing yet.</div>}
                  {(r.notes ?? []).map((n, i) => (
                    <div key={i} className="recent-why" title={`${n.author} · ${new Date(n.ts * 1000).toLocaleString()}`}>
                      {n.text}
                    </div>
                  ))}
                  <form
                    className="report-done-add"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const text = noteDraft[r.id]?.trim();
                      if (!text) return;
                      void act(async () => {
                        await reportApi.note(r.id, text);
                        setNoteDraft((d) => ({ ...d, [r.id]: "" }));
                      });
                    }}
                  >
                    <input value={noteDraft[r.id] ?? ""} onChange={(e) => setNoteDraft((d) => ({ ...d, [r.id]: e.target.value }))} placeholder="Add what was done…" />
                    <button type="submit" disabled={!noteDraft[r.id]?.trim()}>Add</button>
                  </form>
                </div>
                {openReport?.id === r.id && <pre className="health-pre">{openReport.text}</pre>}
              </div>
              <div className="recent-actions">
                <select
                  className={`report-state report-${st}`}
                  value={st}
                  title="Closed is done for ever: it leaves this list"
                  onChange={(e) => void act(() => reportApi.setState(r.id, e.target.value))}
                >
                  <option value="new">No status</option>
                  <option value="in_progress">In progress</option>
                  <option value="closed">Closed</option>
                </select>
                <button className="link" onClick={() => showReport(r)}>{openReport?.id === r.id ? "Hide" : "Trace"}</button>
                {link ? (
                  <a className="link" href={link}>Replay at step</a>
                ) : (
                  onReplay && r.game_id && <button className="link" onClick={() => onReplay(r.game_id!)}>Replay</button>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      <h2 className="decks-title">
        Recent server errors · {health.recent_errors.length}{" "}
        <button className="link" onClick={() => setShowErrors((v) => !v)}>{showErrors ? "hide" : "show"}</button>
      </h2>
      {showErrors && (
        <ul className="recent-games">
          {[...health.recent_errors].reverse().map((e, i) => (
            <li key={i} className="recent-game admin-flag">
              <div>
                <div className="recent-seats">
                  <span className={`badge ${e.level === "ERROR" ? "badge-lost" : ""}`}>{e.level}</span>
                  {e.event ?? e.msg}
                  {e.game_id ? <span className="muted"> · <code>{String(e.game_id)}</code></span> : null}
                </div>
                <div className="recent-meta muted">
                  {new Date(e.t * 1000).toLocaleString()} · {e.logger}
                  {e.event ? ` · ${Object.entries(e).filter(([k]) => !["ts", "t", "level", "logger", "event", "exc", "game_id"].includes(k)).map(([k, v]) => `${k}=${String(v)}`).join(" ")}` : ""}
                </div>
                {e.exc && <pre className="health-pre">{e.exc}</pre>}
              </div>
            </li>
          ))}
        </ul>
      )}

      {health.notices.length > 0 && (
        <>
          <h2 className="decks-title">Last digest</h2>
          <pre className="health-pre">{health.notices[health.notices.length - 1].text}</pre>
        </>
      )}
    </>
  );
}

function fmtAge(s: number): string {
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  return `${Math.floor(s / 86400)} d ${Math.round((s % 86400) / 3600)} h`;
}
