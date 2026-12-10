import { useState } from "react";
import { requestLink, signInPassword } from "./api";

/** Sign-in: email + optional password. A filled password signs in directly
 * (set one from the account bar after your first magic-link sign-in);
 * left empty, the button emails a magic link — which is also the
 * forgot-password path. The server never says whether an email is allowed.
 * With the `open_signin` feature flag (Admin page) the email alone creates
 * the account and signs in at once — no link. With `open_signup` any
 * address gets a link (the account is made when it is clicked), so the
 * screen offers sign-up and drops "if that address is on the list". */
export function Login({ error, open, signup }: { error?: string | null; open?: boolean; signup?: boolean }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");
  const [how, setHow] = useState<string | undefined>();
  const [pwError, setPwError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    setState("sending");
    setPwError(null);
    if (password) {
      try {
        await signInPassword(email.trim(), password);
        window.location.assign("/"); // cookie is set; reload so the app fetches /api/me
      } catch (err) {
        setState("idle");
        setPwError(String(err).includes("429") ? "Too many attempts — wait a bit or use a sign-in link." : "Wrong email or password.");
      }
      return;
    }
    try {
      const r = await requestLink(email.trim());
      if (r.signed_in) {
        window.location.assign("/");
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
        <p>
          {open
            ? "Testing build — enter an email to sign in."
            : signup
              ? "Sign in or sign up with your email."
              : "Private beta — sign in with your email."}
        </p>
      </div>
      {error === "expired" && <div className="gen-error login-error">That link expired or was already used. Ask for a new one.</div>}
      {state !== "sent" ? (
        <form className="login-form" onSubmit={submit}>
          <input type="email" autoComplete="email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          {!open && (
            <input
              type="password"
              autoComplete="current-password"
              placeholder="Password (blank → email me a link)"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          )}
          <button className="primary" disabled={state === "sending" || !email.trim()}>
            {state === "sending"
              ? open || password
                ? "Signing in…"
                : "Sending…"
              : open || password
                ? "Sign in"
                : "Send me a sign-in link"}
          </button>
          {pwError && <span className="gen-error">{pwError}</span>}
          {state === "failed" && <span className="gen-error">Couldn't reach the server. Try again.</span>}
        </form>
      ) : (
        <div className="login-sent">
          <p>
            {how === "resend"
              ? `${signup ? "A" : "If that address is on the list, a"} sign-in link is on its way from login@blastedstudios.com — check spam if it isn't there in a minute. It works for 15 minutes.`
              : `${signup ? "The host has your" : "If that address is on the list, the host has your"} sign-in link and will send it to you — it works for 15 minutes.`}
          </p>
          <button className="ghost" onClick={() => setState("idle")}>Use a different email</button>
        </div>
      )}
      {!open && !signup && <p className="muted login-foot">No account? Ask the host to add your email.</p>}
    </main>
  );
}
