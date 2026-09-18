import type { ReactNode } from "react";
import { ManaText } from "./ManaText";

/**
 * A line of rules text as the engine writes it. XMage's rules are markup for
 * its own client, and that markup is the printed card's: `<i>Channel</i>
 * &mdash; …` is an ability word, a trailing `<i>(…)</i>` reminder text, `<br>`
 * a line break, `&bull;` a modal bullet. The seat passes it through untouched
 * (`Fmt.rules`); this renders exactly that vocabulary — `<i>`, `<b>`, `<br>`
 * and the handful of entities the engine uses — and shows anything else as the
 * literal text it is. No HTML is ever handed to the DOM. Mana symbols inside
 * the text runs render as usual.
 */
const MARKUP = /<(\/?)(i|b|br)\s*\/?>|&(mdash|bull|amp|lt|gt|quot|nbsp|ouml|Aelig|acirc|#\d+);/gi;

const ENTITIES: Record<string, string> = {
  mdash: "—",
  bull: "•",
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  nbsp: " ",
  ouml: "ö",
  aelig: "Æ",
  acirc: "â",
};

function entity(name: string): string {
  if (name.startsWith("#")) return String.fromCodePoint(Number(name.slice(1)));
  return ENTITIES[name.toLowerCase()] ?? `&${name};`;
}

type Frame = { tag: "i" | "b" | null; children: ReactNode[]; text: string };

export function RulesText({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  if (!MARKUP.test(text)) return <ManaText text={text} />;
  MARKUP.lastIndex = 0;
  const stack: Frame[] = [{ tag: null, children: [], text: "" }];
  let key = 0;
  const flush = (f: Frame) => {
    if (f.text) f.children.push(<ManaText key={key++} text={f.text} />);
    f.text = "";
  };
  const closeTop = () => {
    const f = stack.pop()!;
    flush(f);
    const parent = stack[stack.length - 1];
    parent.children.push(f.tag === "i" ? <i key={key++}>{f.children}</i> : <b key={key++}>{f.children}</b>);
  };
  let last = 0;
  for (const m of text.matchAll(MARKUP)) {
    const top = stack[stack.length - 1];
    top.text += text.slice(last, m.index);
    last = m.index! + m[0].length;
    if (m[3] !== undefined) {
      top.text += entity(m[3]);
    } else if (m[2].toLowerCase() === "br") {
      flush(top);
      top.children.push(<br key={key++} />);
    } else if (m[1]) {
      // A stray close tag is just text; a mismatched one closes what is open.
      if (stack.length > 1) closeTop();
      else top.text += m[0];
    } else {
      flush(top);
      stack.push({ tag: m[2].toLowerCase() as "i" | "b", children: [], text: "" });
    }
  }
  stack[stack.length - 1].text += text.slice(last);
  while (stack.length > 1) closeTop();
  flush(stack[0]);
  return <>{stack[0].children}</>;
}
