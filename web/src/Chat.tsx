import { useEffect, useRef, useState } from "react";
import type { ChatRefusal, GameEvent } from "./types";

/** How long one message may be — the server's limit (`game_socket.CHAT_MAX_CHARS`). */
export const CHAT_MAX_CHARS = 500;

/**
 * The table's chat (docs/game-runtime.md "Player chat"): the log's sibling,
 * not the log. Every line here is a `chat.message` event on the stream — the
 * log carries them too — with a composer for whoever is seated. A spectator
 * sees the same conversation without the composer; a table whose host turned
 * chat off has no panel at all (the caller decides that).
 */
export function ChatPanel({
  messages,
  seat,
  canSend,
  finished,
  refused,
  onSend,
  onClose,
  seatLabel,
}: {
  messages: GameEvent[];
  seat: string | null;
  canSend: boolean;
  finished: boolean;
  refused: ChatRefusal | null;
  onSend: (text: string) => void;
  onClose: () => void;
  seatLabel: (seat?: string) => string;
}) {
  const listRef = useRef<HTMLOListElement>(null);
  const [draft, setDraft] = useState("");
  useEffect(() => {
    listRef.current?.scrollTo(0, listRef.current.scrollHeight);
  }, [messages]);
  // A line the server refused (the rate limit, or a socket that dropped under
  // us) comes back to the box with the reason under it, so nothing a player
  // typed is lost to a refusal nobody saw. Anything typed since wins.
  useEffect(() => {
    if (refused) setDraft((d) => (d.trim() ? d : refused.text));
  }, [refused]);

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    onSend(text);
    setDraft("");
  };

  return (
    <section className="chat">
      <h2>
        <span>Chat</span>
        <button className="x chat-close" title="Close the chat" aria-label="Close the chat" onClick={onClose}>
          ×
        </button>
      </h2>
      <ol ref={listRef}>
        {messages.map((m) => (
          <li key={m.seq} className={`said ${m.seat === seat ? "mine" : ""}`}>
            <span className="who">{String(m.data.name ?? seatLabel(m.seat))}:</span> {String(m.data.text ?? "")}
          </li>
        ))}
        {messages.length === 0 && <li className="muted">Nothing said yet.</li>}
      </ol>
      {canSend && !finished ? (
        <form
          className="chat-compose"
          onSubmit={(e) => {
            e.preventDefault();
            send();
          }}
        >
          <input
            value={draft}
            maxLength={CHAT_MAX_CHARS}
            placeholder="Say something to the table"
            aria-label="Say something to the table"
            onChange={(e) => setDraft(e.target.value)}
          />
          <button type="submit" disabled={!draft.trim()}>
            Send
          </button>
          {refused && (
            <p className="chat-refused" role="alert">
              {refused.message}
            </p>
          )}
          <p className="chat-note muted">Chat is part of the game's record — anyone who can watch this game can read it.</p>
        </form>
      ) : (
        <p className="chat-note muted">
          {finished ? "This game is over — its chat is part of the record." : "You're watching: the chat is read-only."}
        </p>
      )}
    </section>
  );
}

/** A speech bubble: the chat's icon in the header while the panel is closed. */
export function ChatIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M2.5 4.5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H7l-4 3.5v-3.5a.5.5 0 0 1 0-.1z" />
    </svg>
  );
}
