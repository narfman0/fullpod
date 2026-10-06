import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CardLookups } from "./Board";
import { CardDetail, type TokenArtInfo } from "./CardSheet";
import { printedName } from "./faceDown";
import type { BoardCard, BoardPlayer, Card } from "./types";

/** How long the mouse rests on a card before the peek shows: long enough that
 *  sweeping across the hand doesn't flash every card, short enough to feel
 *  like hover. */
const PEEK_DELAY_MS = 180;
/** No peek this long after a touch (a hybrid laptop's touchscreen). */
const TOUCH_QUIET_MS = 1000;
const GAP = 10;
const MARGIN = 8;

const canHover = () => window.matchMedia("(hover: hover)").matches;
let lastTouch = 0;
if (typeof window !== "undefined") {
  window.addEventListener(
    "pointerdown",
    (e) => {
      if (e.pointerType !== "mouse") lastTouch = Date.now();
    },
    true,
  );
}

/** A pointerenter that is a real mouse hover. pointerType alone is not
 *  enough: after a touch, Chrome's post-layout hover update fires pointerenter
 *  as "mouse" on whatever slid under the last touch point (a card played from
 *  the hand shifts the rest). So: a device that hovers, and no touch in the
 *  last second. */
export function isHover(e: React.PointerEvent<HTMLElement>): boolean {
  return e.pointerType === "mouse" && canHover() && Date.now() - lastTouch >= TOUCH_QUIET_MS;
}

export interface PeekProps {
  onPointerEnter: (e: React.PointerEvent<HTMLElement>) => void;
  onPointerLeave: () => void;
  onFocus: (e: React.FocusEvent<HTMLElement>) => void;
  onBlur: () => void;
}

export interface PeekState {
  card: BoardCard;
  /** What the mouse is on: the peek is placed beside it and dies with it. */
  anchor: HTMLElement;
}

/**
 * Desktop hover reader. A mouse resting on a card (on the board, in hand, an
 * option button, a log mention) shows its detail beside it, without a
 * backdrop and without taking the pointer — the click stays the action.
 * Touch never peeks (pointerType gate); a phone reads by holding. Keyboard
 * focus peeks too, so tabbing through the options reads them.
 *
 * `bind(card)` gives the props to spread on the hovered element; `ensure`
 * is asked for the printed card as the peek opens (image, oracle text).
 */
export function usePeek(ensure?: (name: string) => unknown) {
  const [peek, setPeek] = useState<PeekState | null>(null);
  const timer = useRef<number | null>(null);
  const cancel = useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);
  const close = useCallback(() => {
    cancel();
    setPeek(null);
  }, [cancel]);
  const bind = useCallback(
    (card: BoardCard): PeekProps => {
      const open = (anchor: HTMLElement) => {
        cancel();
        timer.current = window.setTimeout(() => {
          timer.current = null;
          void ensure?.(printedName(card));
          setPeek({ card, anchor });
        }, PEEK_DELAY_MS);
      };
      return {
        onPointerEnter: (e) => {
          if (isHover(e)) open(e.currentTarget);
        },
        onPointerLeave: close,
        onFocus: (e) => {
          // Only keyboard focus: a tap or click focuses a button too.
          if (e.currentTarget.matches(":focus-visible")) open(e.currentTarget);
        },
        onBlur: close,
      };
    },
    [cancel, close, ensure],
  );
  // Pressing anywhere is an action (or a hold → the sheet): the peek gets out
  // of the way — including one still on its timer, so a quick click never
  // gets a peek after the fact. Scrolling moves the anchor from under it.
  useEffect(() => {
    window.addEventListener("pointerdown", close, true);
    window.addEventListener("scroll", close, true);
    return () => {
      window.removeEventListener("pointerdown", close, true);
      window.removeEventListener("scroll", close, true);
    };
  }, [close]);
  return { peek, bind, close };
}

/** Press (tap / hold) and peek (hover) props on one element: both listen for
 *  pointerleave, so merge rather than let one spread clobber the other. */
export function withPeek<T extends { onPointerLeave: () => void }>(press: T, peek?: PeekProps): T {
  if (!peek) return press;
  return {
    ...press,
    ...peek,
    onPointerLeave: () => {
      press.onPointerLeave();
      peek.onPointerLeave();
    },
  };
}

/** Place the box beside its anchor: right, else left, else above, else below;
 *  always inside the viewport. Shared with the card's tap-menu, which hangs
 *  off a card the same way. */
export function place(anchor: DOMRect, w: number, h: number): { left: number; top: number } {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const clampY = (y: number) => Math.max(MARGIN, Math.min(y, vh - MARGIN - h));
  const clampX = (x: number) => Math.max(MARGIN, Math.min(x, vw - MARGIN - w));
  const mid = anchor.top + anchor.height / 2 - h / 2;
  if (anchor.right + GAP + w <= vw - MARGIN) return { left: anchor.right + GAP, top: clampY(mid) };
  if (anchor.left - GAP - w >= MARGIN) return { left: anchor.left - GAP - w, top: clampY(mid) };
  if (anchor.top - GAP - h >= MARGIN) return { left: clampX(anchor.left), top: anchor.top - GAP - h };
  return { left: clampX(anchor.left), top: clampY(anchor.bottom + GAP) };
}

export function CardPeek({
  peek,
  info,
  image,
  lookups,
  board,
  tokenArt,
  dimmed,
  record,
  onGone,
}: {
  peek: PeekState;
  info?: Card;
  /** The board's image for this card (chosen printing); see `CardDetail`. */
  image?: string;
  lookups?: CardLookups;
  board?: BoardPlayer[] | null;
  /** This token's resolved art, read-only here — the picker only lives in the sheet. */
  tokenArt?: TokenArtInfo;
  /** Why the board dims this card right now; see `CardDetail`. */
  dimmed?: string;
  /** A finished game's record; see `CardDetail`. */
  record?: boolean;
  /** The anchor left the page (the option was answered, the card moved). */
  onGone: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    if (!peek.anchor.isConnected) return onGone();
    const box = ref.current;
    if (!box) return;
    setPos(place(peek.anchor.getBoundingClientRect(), box.offsetWidth, box.offsetHeight));
    // Re-place when the content changes size (the printed card arriving).
  }, [peek, info, board, onGone]);
  return (
    <div ref={ref} className="card-peek" role="tooltip" aria-label={peek.card.name} style={pos ?? { left: -9999, top: 0 }}>
      <CardDetail card={peek.card} info={info} image={image} lookups={lookups} board={board} tokenArt={tokenArt} dimmed={dimmed} record={record} />
    </div>
  );
}
