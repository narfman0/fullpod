import { useEffect, useState } from "react";
import { ManaText } from "./ManaText";
import type { BoardCard, Card } from "./types";

/**
 * Log text with tappable card mentions. Engine log lines name cards as
 * `Name [58c]` — the first 3 chars of the object UUID. We parse those spans
 * (never fuzzy-match names), hide the `[58c]` from the visible text, and turn
 * the name into a link that opens the card sheet — preferring the live board
 * permanent (same uid) so the sheet shows current state, falling back to the
 * printed card by name.
 */
const REF = /\s*\[([0-9a-f]{3})\]/g;

export interface MentionContext {
  /** Printed-card cache lookup (shared with the board's lazy fetcher). */
  card: (name: string) => Card | undefined;
  /** Fetch + cache printed data; resolves null for names that don't exist. */
  ensure: (name: string) => Promise<Card | null>;
  /** Live board permanent whose engine uuid starts with the log ref. */
  byUid: (uid: string) => BoardCard | undefined;
  /** Open the card sheet. */
  open: (card: BoardCard) => void;
  /** Glow the matching board card while a mention is hovered/held. */
  highlight?: (uid: string | null) => void;
}

// The log ref tells us *where* the name ends but not where it starts, and card
// names contain commas ("Oloro, Ageless Ascetic"). So: take the last few words
// before the ref and validate suffixes longest-first against the exact-name
// card lookup. Grounded in real names — no fuzzy matching. Cached per span.
const resolvedSpans = new Map<string, string | null>();

function suffixCandidates(span: string): string[] {
  const words = span.split(" ");
  const out: string[] = [];
  for (let i = 0; i < words.length; i++) {
    const s = words
      .slice(i)
      .join(" ")
      .replace(/^["'(]+/, "");
    if (s && /^[A-Z0-9]/.test(s)) out.push(s);
  }
  return out;
}

async function resolveSpan(span: string, ensure: MentionContext["ensure"]): Promise<string | null> {
  const cached = resolvedSpans.get(span);
  if (cached !== undefined) return cached;
  let name: string | null = null;
  for (const candidate of suffixCandidates(span)) {
    const card = await ensure(candidate);
    if (card) {
      name = card.name;
      break;
    }
  }
  resolvedSpans.set(span, name);
  return name;
}

function Mention({ span, uid, ctx }: { span: string; uid: string; ctx: MentionContext }) {
  const boardCard = ctx.byUid(uid);
  const [name, setName] = useState<string | null>(boardCard?.name ?? resolvedSpans.get(span) ?? null);
  useEffect(() => {
    if (name !== null) return;
    let live = true;
    void resolveSpan(span, ctx.ensure).then((n) => live && n && setName(n));
    return () => {
      live = false;
    };
  }, [span, name, ctx]);

  // Until (unless) the span resolves to a real card name, show it as plain text.
  if (!name || !span.endsWith(name)) return <ManaText text={span} />;
  const prefix = span.slice(0, span.length - name.length);
  return (
    <>
      {prefix && <ManaText text={prefix} />}
      <a
        className="mention"
        role="button"
        tabIndex={0}
        onClick={() => ctx.open(ctx.byUid(uid) ?? { name })}
        onMouseEnter={() => ctx.highlight?.(uid)}
        onMouseLeave={() => ctx.highlight?.(null)}
      >
        {name}
      </a>
    </>
  );
}

/** A log line: ManaText plus card mentions (when a MentionContext is given). */
export function LogText({ text, ctx, className }: { text: string; ctx?: MentionContext; className?: string }) {
  const matches = ctx ? [...text.matchAll(REF)] : [];
  if (!matches.length) return <ManaText text={text} className={className} />;
  const nodes: React.ReactNode[] = [];
  let last = 0;
  for (const m of matches) {
    const pre = text.slice(last, m.index);
    // The mention span: the tail of the text before the ref (bounded at the
    // previous mention), at most 8 words — long enough for any card name.
    const words = pre.split(" ");
    const span = words.slice(Math.max(0, words.length - 8)).join(" ");
    const head = pre.slice(0, pre.length - span.length);
    if (head) nodes.push(<ManaText key={nodes.length} text={head} />);
    nodes.push(<Mention key={nodes.length} span={span} uid={m[1]} ctx={ctx!} />);
    last = m.index! + m[0].length;
  }
  if (last < text.length) nodes.push(<ManaText key={nodes.length} text={text.slice(last)} />);
  return <span className={className}>{nodes}</span>;
}
