// The tap-menu a card opens when the pending decision offers several things
// to do with it (docs/board-ui.md "Several activations on one card"). It hangs
// off the card the way the desktop reader does, so the card it belongs to is
// never in doubt, and it is the whole control while it is open: a pick
// answers, anything else closes it.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { place } from "../CardPeek";
import { ManaText } from "../ManaText";
import type { DecisionOption } from "../types";

export function CardMenu({
  card,
  name,
  options,
  onPick,
  onClose,
}: {
  /** The card's engine short id — the menu finds its rendered face by `data-id`. */
  card: string;
  name?: string;
  options: DecisionOption[];
  onPick: (id: string) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  // Placed against whichever face is on screen — in hand, on the battlefield,
  // in a zone viewer, on a focused board — and gone with it: a card that left
  // the page has no menu (the decision moved on under it).
  const replace = useCallback(() => {
    const anchor = document.querySelector<HTMLElement>(`[data-id="${CSS.escape(card)}"]`);
    const box = ref.current;
    if (!box) return;
    if (!anchor) {
      onClose();
      return;
    }
    setPos(place(anchor.getBoundingClientRect(), box.offsetWidth, box.offsetHeight));
  }, [card, onClose]);
  useLayoutEffect(replace, [replace, options]);
  useEffect(() => {
    // A press anywhere else is "never mind"; scrolling or a resize moves the
    // card, so the menu follows. The card's own face is not "anywhere else":
    // a tap is pointerdown then pointerup, and closing on the press would let
    // the tap that follows reopen the menu it just shut — so the face is left
    // to `onTap`, whose toggle is what makes a second tap close it.
    const outside = (e: PointerEvent) => {
      const target = e.target instanceof Element ? e.target : null;
      if (ref.current?.contains(target)) return;
      if (target?.closest(`[data-id="${CSS.escape(card)}"]`)) return;
      onClose();
    };
    window.addEventListener("pointerdown", outside);
    window.addEventListener("scroll", replace, true);
    window.addEventListener("resize", replace);
    return () => {
      window.removeEventListener("pointerdown", outside);
      window.removeEventListener("scroll", replace, true);
      window.removeEventListener("resize", replace);
    };
  }, [card, onClose, replace]);
  return (
    // Before it is placed it sits at the corner, hidden rather than parked
    // off-screen: a label's mana glyphs are lazy images, and off-screen they
    // would never load — the row would measure and stay a line short.
    <div ref={ref} className="card-menu" role="menu" aria-label={name ? `${name}: what to do` : "What to do"} style={pos ?? { left: 0, top: 0, visibility: "hidden" }}>
      {options.map((o, i) => (
        <button
          key={o.id}
          type="button"
          role="menuitem"
          title={o.detail}
          // The first item takes focus so the keyboard is in the menu at
          // once: Tab walks it, Enter picks, 1-9 and Esc are the decision's
          // own keys (`shortcuts.tsx`), pointed at the menu while it is open.
          autoFocus={i === 0}
          onClick={() => onPick(o.id)}
        >
          {i < 9 && <span className="menu-key" aria-hidden>{i + 1}</span>}
          {/* One span, so the label is one flex item that wraps as a block —
              a bare ManaText would lay its text and glyphs out as a row. */}
          <span className="menu-label"><ManaText text={o.label} /></span>
        </button>
      ))}
      <button type="button" className="link" onClick={onClose}>
        Cancel
      </button>
    </div>
  );
}
