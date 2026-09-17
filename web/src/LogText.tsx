import { useEffect, useState } from "react";
import type { PeekProps } from "./CardPeek";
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
  /** Desktop hover reader props for a card (`usePeek().bind`). */
  peek?: (card: BoardCard) => PeekProps;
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
        {...ctx.peek?.(boardCard ?? { name })}
      >
        {name}
      </a>
    </>
  );
}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Text in which exact, server-supplied card names become sheet links: decision
 * prompts ("Your hand: A, B, C", "Incoming attackers: …"), option labels and
 * the not-targetable hint all name cards as plain text. `names` are known
 * names (option refs, the board) — never guessed from the text — matched
 * longest-first so "Llanowar Elves" wins over "Elves". Nothing fuzzy.
 */
export function NamedText({ text, names, ctx, className }: { text: string; names: Iterable<string>; ctx: MentionContext; className?: string }) {
  const list = [...new Set(names)].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!list.length) return <ManaText text={text} className={className} />;
  const re = new RegExp(`(?<![\\w])(?:${list.map(escapeRe).join("|")})(?![\\w])`, "g");
  const nodes: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index! > last) nodes.push(<ManaText key={nodes.length} text={text.slice(last, m.index)} />);
    nodes.push(<NameLink key={nodes.length} name={m[0]} ctx={ctx} />);
    last = m.index! + m[0].length;
  }
  if (!nodes.length) return <ManaText text={text} className={className} />;
  if (last < text.length) nodes.push(<ManaText key={nodes.length} text={text.slice(last)} />);
  return <span className={className}>{nodes}</span>;
}

/** A card name in prompt text that opens the sheet: the live permanent when
 *  `card` (a board card) is given, else the printed card by name. */
export function NameLink({ name, card, ctx }: { name: string; card?: BoardCard; ctx: MentionContext }) {
  return (
    <a
      className="mention"
      role="button"
      tabIndex={0}
      onClick={(e) => {
        e.stopPropagation();
        void ctx.ensure(name);
        ctx.open(card ?? { name });
      }}
      {...ctx.peek?.(card ?? { name })}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          e.stopPropagation();
          void ctx.ensure(name);
          ctx.open(card ?? { name });
        }
      }}
    >
      {name}
    </a>
  );
}

/** A log line: ManaText plus card mentions (when a MentionContext is given).
 *  `names`: exact card names to link in the parts that carry no engine ref
 *  (decision lines name cards without one). */
export function LogText({ text, ctx, names, className }: { text: string; ctx?: MentionContext; names?: Iterable<string>; className?: string }) {
  const matches = ctx ? [...text.matchAll(REF)] : [];
  if (!matches.length) {
    if (ctx && names) return <NamedText text={text} names={names} ctx={ctx} className={className} />;
    return <ManaText text={text} className={className} />;
  }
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
