import { useEffect, useState } from "react";
import { getPlans, patreon } from "./api";
import type { Me, Plans } from "./types";

/** What the Patreon callback left in the address (`#account?patreon=…`), in words. */
const OUTCOME: Record<string, string> = {
  linked: "Patreon linked. Your plan follows your pledge from here on.",
  taken: "That Patreon account is already linked to a different account here.",
  error: "Linking Patreon didn't work — try again.",
};

/**
 * The plans, on the Account sheet (docs/plans.md): what each one is, which
 * one this account has, and the Patreon link that makes a pledge a plan
 * (docs/patreon.md). The game itself is the same on every plan; the server
 * is the one source for what each grants.
 */
export function PlansSection({ me, outcome }: { me: Me | null; /** `linked` | `taken` | `error`, from the Patreon callback. */ outcome?: string | null }) {
  const [sheet, setSheet] = useState<Plans | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    getPlans().then(setSheet).catch(() => setSheet(null));
  }, []);
  if (!sheet || !me) return null;
  const mine = me.plan === "owner" ? "pro" : me.plan;
  const link = me.patreon;
  const game = sheet.estimates_usd.game ?? 0;
  const connect = async () => {
    setBusy(true);
    try {
      window.location.assign(await patreon.link());
    } catch (e) {
      setError(String(e));
      setBusy(false);
    }
  };
  const unlink = async () => {
    if (!window.confirm("Unlink Patreon? The plan your pledge gives you here stops; the pledge itself is Patreon's to cancel.")) return;
    try {
      await patreon.unlink();
      window.location.reload();
    } catch (e) {
      setError(String(e));
    }
  };
  return (
    <>
      <h3>Plan</h3>
      <p className="muted">
        Every plan plays unlimited games against the built-in AI with every card. Plans differ in ads and in the monthly credit
        AI opponents and reviews draw on{game > 0 ? ` — about $${game.toFixed(2)} per AI opponent in a game` : ""}.
      </p>
      {outcome && OUTCOME[outcome] && <p className={outcome === "linked" ? "plan-note" : "error"}>{OUTCOME[outcome]}</p>}
      <ul className="plans">
        {sheet.plans.map((p) => (
          <li key={p.id} className={`plan ${p.id === mine ? "mine" : ""}`}>
            <div className="plan-head">
              <strong>{p.name}</strong>
              <span className="muted">{p.price_usd == null ? "free" : `$${p.price_usd.toFixed(p.price_usd % 1 ? 2 : 0)}/month`}</span>
            </div>
            <p className="muted">{p.blurb}</p>
            <ul>
              {p.perks.map((perk) => (
                <li key={perk}>{perk}</li>
              ))}
              {p.monthly_credit_usd > 0 && <li>${p.monthly_credit_usd.toFixed(2)} credit each month</li>}
            </ul>
            {p.id === mine && <span className="plan-mine">Your plan</span>}
          </li>
        ))}
      </ul>
      {sheet.patreon.enabled ? (
        <>
          {link ? (
            <p className="muted">
              Patreon: linked{link.name ? ` as ${link.name}` : ""} ·{" "}
              {link.status === "unlinked"
                ? "Patreon stopped honouring the link — link it again"
                : link.plan === "free"
                  ? "no active pledge that includes a plan"
                  : `your pledge is the ${link.plan} plan`}
              .
            </p>
          ) : (
            <p className="muted">Paid plans are a Patreon pledge. Pledge there, then link your Patreon account here; cancelling is done on Patreon.</p>
          )}
          <div className="sheet-actions">
            {sheet.patreon.url && (
              <a className="button" href={sheet.patreon.url} target="_blank" rel="noreferrer">
                {mine === "free" ? "Support on Patreon" : "Manage on Patreon"}
              </a>
            )}
            {(!link || link.status === "unlinked") && (
              <button disabled={busy} onClick={connect}>
                {link ? "Link Patreon again" : "Link Patreon"}
              </button>
            )}
            {link && (
              <button className="link" onClick={unlink}>
                Unlink
              </button>
            )}
          </div>
        </>
      ) : (
        <p className="muted">Paid plans aren't on sale yet — the host sets plans by hand for now.</p>
      )}
      {error && <p className="error">{error}</p>}
    </>
  );
}

/**
 * An ad slot (docs/plans.md "Ads"): shown to accounts the server says see
 * ads (`me.ads`), in the lobby and never on the board. No ad network is
 * connected — the slot carries the house ad, and is where one would go.
 */
export function AdSlot({ onPlans }: { onPlans: () => void }) {
  return (
    <aside className="ad-slot" aria-label="Advertisement">
      <span className="ad-label muted">Ad</span>
      <span className="ad-copy">Full Pod is free to play. Supporters remove ads and get credit for AI opponents.</span>
      <button className="link" onClick={onPlans}>
        See plans
      </button>
    </aside>
  );
}
