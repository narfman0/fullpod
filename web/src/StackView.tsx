import { CardImage } from "./CardImage";
import type { ImageLookup } from "./Board";
import type { StackItem } from "./types";

/**
 * The stack, in the game area: what's about to resolve, whose it is, what it
 * targets — visible while the priority prompt is open, so answering doesn't
 * require holding the stack in your head. Top of stack (next to resolve)
 * renders first. Tap an item to inspect it in the card sheet.
 */
export function StackView({
  items,
  images,
  youName,
  onInspect,
}: {
  items: StackItem[];
  images: ImageLookup;
  youName?: string;
  onInspect: (item: StackItem) => void;
}) {
  if (!items.length) return null;
  return (
    <div className="stack-panel" data-zone="stack" aria-label="The stack">
      <div className="stack-title">Stack · top resolves first</div>
      {items.map((item, i) => {
        const cardName = item.source_card ?? item.name;
        return (
          <button key={item.id ?? `${item.name}-${i}`} data-id={item.id} className={`stack-item ${i === 0 ? "stack-top" : ""}`} onClick={() => onInspect(item)}>
            <CardImage src={images(cardName)} name={cardName} size="small" className="stack-thumb" />
            <span className="stack-info">
              <span className="stack-name">{item.name}</span>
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
