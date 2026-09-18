import { useLayoutEffect, useRef, useState } from "react";
import { CardImage } from "./CardImage";
import type { ImageLookup } from "./Board";
import { updateSettings, useSettings } from "./settings";
import type { StackItem } from "./types";

/** How far a pointer moves on the title before it is a drag, not a tap. */
const DRAG_SLOP = 4;
/** The title bar never leaves the table area by more than this (px). */
const EDGE = 4;

type Pos = { x: number; y: number };

/** Keep a panel of `w` × `h` inside `area`; a panel taller than the area
 *  hangs from its top. */
function clamp(pos: Pos, w: number, h: number, area: DOMRect): Pos {
  const x = Math.min(Math.max(pos.x, area.left + EDGE), Math.max(area.left + EDGE, area.right - w - EDGE));
  const y = Math.min(Math.max(pos.y, area.top + EDGE), Math.max(area.top + EDGE, area.bottom - h - EDGE));
  return { x, y };
}

/**
 * The stack, in the game area: what's about to resolve, whose it is, what it
 * targets — visible while the priority prompt is open, so answering doesn't
 * require holding the stack in your head. Top of stack (next to resolve)
 * renders first. Tap an item to inspect it in the card sheet.
 *
 * It sits at the top-right of the table until dragged by its title bar
 * (mouse or touch), after which it is fixed where it was dropped, kept
 * inside the table area (never over the hand or the action bar), and
 * remembered per browser (`settings.stackPos`; ↺ on the title takes it
 * home). The position lives in the settings store, not component state:
 * the panel re-renders on every event, and while a drag is in progress the
 * live spot is a ref so a re-render mid-drag doesn't snap it back.
 */
export function StackView({
  items,
  images,
  youName,
  onInspect,
  askingId,
}: {
  items: StackItem[];
  images: ImageLookup;
  youName?: string;
  onInspect: (item: StackItem) => void;
  /** The stack item the pending question is for, if any (its source's id). */
  askingId?: string;
}) {
  const { stackPos } = useSettings();
  const panel = useRef<HTMLDivElement>(null);
  const drag = useRef<{ pointer: number; startX: number; startY: number; fromX: number; fromY: number; moved: boolean } | null>(null);
  const live = useRef<Pos | null>(null);
  // The clamped spot for this render; null = home (sticky at the top-right).
  const [shown, setShown] = useState<Pos | null>(null);

  const wanted = live.current ?? stackPos;
  // Clamp on every render, not only on drop: the viewport changes with the
  // keyboard and orientation. A saved spot that is off the screen entirely
  // (the phone turned) is dropped rather than pinned to an edge forever.
  useLayoutEffect(() => {
    const el = panel.current;
    if (!wanted || !el) {
      if (shown) setShown(null);
      return;
    }
    if (!live.current && (wanted.x >= window.innerWidth || wanted.y >= window.innerHeight)) {
      updateSettings({ stackPos: null });
      return;
    }
    const area = el.parentElement?.getBoundingClientRect() ?? new DOMRect(0, 0, window.innerWidth, window.innerHeight);
    const next = clamp(wanted, el.offsetWidth, el.offsetHeight, area);
    if (!shown || shown.x !== next.x || shown.y !== next.y) setShown(next);
  });

  if (!items.length) return null;

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || !panel.current) return;
    const r = panel.current.getBoundingClientRect();
    drag.current = { pointer: e.pointerId, startX: e.clientX, startY: e.clientY, fromX: r.left, fromY: r.top, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || d.pointer !== e.pointerId) return;
    const dx = e.clientX - d.startX;
    const dy = e.clientY - d.startY;
    if (!d.moved && Math.abs(dx) < DRAG_SLOP && Math.abs(dy) < DRAG_SLOP) return;
    d.moved = true;
    live.current = { x: d.fromX + dx, y: d.fromY + dy };
    // Re-render to apply (and clamp) the live spot without touching storage.
    setShown((s) => (s ? { ...s } : { x: 0, y: 0 }));
  };
  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || d.pointer !== e.pointerId) return;
    drag.current = null;
    e.currentTarget.releasePointerCapture(e.pointerId);
    if (!d.moved) return; // a tap on the title is nothing
    const spot = shown ?? live.current;
    live.current = null;
    if (spot) updateSettings({ stackPos: spot });
  };

  const style = shown ? { position: "fixed" as const, left: shown.x, top: shown.y } : undefined;
  return (
    <div ref={panel} className={`stack-panel ${shown ? "stack-moved" : ""}`} style={style} data-zone="stack" aria-label="The stack">
      <div className="stack-title" onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp} title="Drag to move">
        <span>Stack · top resolves first</span>
        {shown && (
          <button
            className="stack-home"
            title="Put the stack back at the top-right"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={() => {
              live.current = null;
              updateSettings({ stackPos: null });
            }}
          >
            ↺
          </button>
        )}
      </div>
      {items.map((item, i) => {
        const cardName = item.source_card ?? item.name;
        return (
          <button
            key={item.id ?? `${item.name}-${i}`}
            data-id={item.id}
            className={`stack-item ${i === 0 ? "stack-top" : ""} ${askingId && item.id === askingId ? "stack-asking" : ""}`}
            title={askingId && item.id === askingId ? "This is what the current question is for" : undefined}
            onClick={() => onInspect(item)}
          >
            <CardImage src={images({ name: cardName }, item.owner)} name={cardName} size="small" className="stack-thumb" />
            <span className="stack-info">
              <span className="stack-name">{item.name}{item.x !== undefined ? ` (X=${item.x})` : ""}</span>
              {item.owner && <span className={`stack-owner ${item.owner === youName ? "stack-owner-you" : ""}`}>{item.owner}</span>}
              {item.ability_text && <span className="stack-blurb">{item.ability_text}</span>}
              {item.targets && item.targets.length > 0 && (
                <span className="stack-targets">→ {item.targets.map((t) => t.name).join(", ")}</span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}
