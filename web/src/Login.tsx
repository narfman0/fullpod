import { useState } from "react";
import { requestLink } from "./api";

/** Magic-link sign-in. The server never says whether an email is allowed;
 * the paste-link sender means the host hands the link over out of band. */
export function Login({ error }: { error?: string | null }) {
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");
  const [how, setHow] = useState<string | undefined>();
  // FULLPOD_DEV_LOGIN: the server hands an allowlisted requester their own
  // link back, so dev sign-in is one click instead of a courier.
  const [link, setLink] = useState<string | undefined>();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    setState("sending");
    try {
      const r = await requestLink(email.trim());
      setHow(r.sent);
      setLink(r.link);
      setState("sent");
    } catch {
      setState("failed");
    }
  };

  return (
    <main className="lobby login">
      <div className="lobby-head">
        <h1>Full Pod</h1>
        <p>Private beta — sign in with your email.</p>
      </div>
      {error === "expired" && <div className="gen-error login-error">That link expired or was already used. Ask for a new one.</div>}
      {state !== "sent" ? (
        <form className="login-form" onSubmit={submit}>
          <input type="email" autoComplete="email" placeholder="you@example.com" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          <button className="primary" disabled={state === "sending" || !email.trim()}>
            {state === "sending" ? "Sending…" : "Send me a sign-in link"}
          </button>
          {state === "failed" && <span className="gen-error">Couldn't reach the server. Try again.</span>}
        </form>
      ) : (
        <div className="login-sent">
          {link ? (
            <p>
              You're on the list.{" "}
              <a className="primary login-now" href={link}>
                Sign in now →
              </a>
            </p>
          ) : (
          <p>
            {how === "resend"
              ? "If that address is on the list, a sign-in link is on its way — it works for 15 minutes."
              : "If that address is on the list, the host has your sign-in link and will send it to you — it works for 15 minutes."}
          </p>
          )}
          <button className="ghost" onClick={() => setState("idle")}>Use a different email</button>
        </div>
      )}
      <p className="muted login-foot">No account? Ask the host to add your email.</p>
    </main>
  );
}
