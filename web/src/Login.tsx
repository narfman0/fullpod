import { useState } from "react";
import { requestLink } from "./api";

/** Magic-link sign-in. The server never says whether an email is allowed;
 * the paste-link sender means the host hands the link over out of band.
 * With the `open_signin` feature flag (Admin page) the same form creates the
 * account and signs in at once — no link. */
export function Login({ error, open }: { error?: string | null; open?: boolean }) {
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");
  const [how, setHow] = useState<string | undefined>();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    setState("sending");
    try {
      const r = await requestLink(email.trim());
      if (r.signed_in) {
        window.location.assign("/"); // cookie is set; reload so the app fetches /api/me
        return;
      }
      setHow(r.sent);
      setState("sent");
    } catch {
      setState("failed");
    }
  };

  return (
    <main className="lobby login">
      <div className="lobby-head">
        <h1>Full Pod</h1>
        <p>{open ? "Testing build — enter an email to sign in." : "Private beta — sign in with your email."}</p>
      </div>
      {error === "expired" && <div className="gen-error login-error">That link expired or was already used. Ask for a new one.</div>}
      {state !== "sent" ? (
        <form className="login-form" onSubmit={submit}>
          <input type="email" autoComplete="email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          <button className="primary" disabled={state === "sending" || !email.trim()}>
            {state === "sending" ? (open ? "Signing in…" : "Sending…") : open ? "Sign in" : "Send me a sign-in link"}
          </button>
          {state === "failed" && <span className="gen-error">Couldn't reach the server. Try again.</span>}
        </form>
      ) : (
        <div className="login-sent">
          <p>
            {how === "resend"
              ? "If that address is on the list, a sign-in link is on its way from login@blastedstudios.com — check spam if it isn't there in a minute. It works for 15 minutes."
              : "If that address is on the list, the host has your sign-in link and will send it to you — it works for 15 minutes."}
          </p>
          <button className="ghost" onClick={() => setState("idle")}>Use a different email</button>
        </div>
      )}
      {!open && <p className="muted login-foot">No account? Ask the host to add your email.</p>}
    </main>
  );
}
