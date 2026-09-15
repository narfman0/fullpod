import { useState } from "react";

/**
 * Renders text with mana / tap symbols: `{2}{U}{B}`, `{T}`, `{W/U}`, `{2/W}`,
 * `{B/P}`, `{X}`, `{E}`, `{S}`, `{C}` … become inline symbol images hotlinked
 * from Scryfall (same runtime posture as card art — nothing bundled). The
 * original token text is the alt and the fallback, so text-only mode keeps
 * working when images are blocked.
 */
const TOKEN = /\{([^{}]+)\}/g;

function symbolUrl(token: string): string {
  // "{W/U}" -> WU.svg, "{2/W}" -> 2W.svg, "{B/P}" -> BP.svg, "{T}" -> T.svg, "{½}" -> HALF.svg
  const key = token.replace(/\//g, "").replace("½", "HALF").replace("∞", "INFINITY").toUpperCase();
  return `https://svgs.scryfall.io/card-symbols/${encodeURIComponent(key)}.svg`;
}

function Symbol({ token }: { token: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <span className="ms-text">{`{${token}}`}</span>;
  return <img className="ms" src={symbolUrl(token)} alt={`{${token}}`} title={`{${token}}`} loading="lazy" onError={() => setFailed(true)} />;
}

export function ManaText({ text, className }: { text: string | null | undefined; className?: string }) {
  if (!text) return null;
  const parts: (string | { token: string })[] = [];
  let last = 0;
  for (const m of text.matchAll(TOKEN)) {
    if (m.index! > last) parts.push(text.slice(last, m.index));
    parts.push({ token: m[1] });
    last = m.index! + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  if (parts.every((p) => typeof p === "string")) return <span className={className}>{text}</span>;
  return (
    <span className={className}>
      {parts.map((p, i) => (typeof p === "string" ? <span key={i}>{p}</span> : <Symbol key={i} token={p.token} />))}
    </span>
  );
}
