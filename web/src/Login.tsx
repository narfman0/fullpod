import { useState } from "react";
import { requestLink, signInPassword } from "./api";

/** Sign-in and sign-up: email + optional password. A filled password signs
 * in directly (set one from the account bar after your first magic-link
 * sign-in); left empty, the button emails a magic link — which is also the
 * forgot-password path. Any address gets a link, and clicking it is what
 * makes the account, so a new player signs up the same way. */
export function Login({ error }: { error?: string | null }) {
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
        <p>Sign in or sign up with your email.</p>
      </div>
      {error === "expired" && <div className="gen-error login-error">That link expired or was already used. Ask for a new one.</div>}
      {state !== "sent" ? (
        <form className="login-form" onSubmit={submit}>
          <input type="email" autoComplete="email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          <input
            type="password"
            autoComplete="current-password"
            placeholder="Password (blank → email me a link)"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <button className="primary" disabled={state === "sending" || !email.trim()}>
            {state === "sending" ? (password ? "Signing in…" : "Sending…") : password ? "Sign in" : "Send me a sign-in link"}
          </button>
          {pwError && <span className="gen-error">{pwError}</span>}
          {state === "failed" && <span className="gen-error">Couldn't reach the server. Try again.</span>}
        </form>
      ) : (
        <div className="login-sent">
          <p>
            {how === "resend"
              ? "A sign-in link is on its way from login@blastedstudios.com — check spam if it isn't there in a minute. It works for 15 minutes."
              : "The host has your sign-in link and will send it to you — it works for 15 minutes."}
          </p>
          <button className="ghost" onClick={() => setState("idle")}>Use a different email</button>
        </div>
      )}
      <p className="muted login-foot">New here? Enter your email and click the link we send — that makes your account.</p>
    </main>
  );
}
