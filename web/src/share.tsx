// Copying a link, in one place: the share links of docs/share-replays.md
// ("Share links"), the table link of docs/multiplayer-pods.md, and the
// clipboard with its prompt fallback (a browser that refuses the clipboard
// still shows the link to copy by hand). Every "copy link" in the client is
// a `ShareButton`: the share glyph, a ✓ for a moment once copied.
import { useEffect, useRef, useState } from "react";
import { Glyph } from "./glyphs";

/** A public game's replay, openable by anyone — no account needed
 *  (`#share/<id>` in App.tsx). */
export function shareLink(gameId: string): string {
  return `${location.origin}/#share/${gameId}`;
}

/** Put `text` on the clipboard; when the browser won't, show it in a prompt
 *  so it can be copied by hand. True when the clipboard took it. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    window.prompt("Share this link:", text);
    return false;
  }
}

/** `[copied, copy]`: `copied` is true for `ms` after a copy that reached the
 *  clipboard, so a button can show the ✓. */
export function useCopy(ms = 1500): [boolean, (text: string) => Promise<void>] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = async (text: string) => {
    if (await copyText(text)) {
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), ms);
    }
  };
  return [copied, copy];
}

/** The share glyph; copies `url`, then shows a ✓ for a moment. The words
 *  stay in `title` and `aria-label`. */
export function ShareButton({ url, title, label = "Copy link", className }: { url: string; title?: string; label?: string; className?: string }) {
  const [copied, copy] = useCopy();
  return (
    <button
      type="button"
      className={`link glyph ${copied ? "copied" : ""} ${className ?? ""}`.trim()}
      title={copied ? "Copied" : (title ?? label)}
      aria-label={copied ? "Copied" : label}
      aria-live="polite"
      onClick={() => void copy(url)}
    >
      {copied ? <span className="glyph-copied">✓</span> : <Glyph name="share" />}
    </button>
  );
}
