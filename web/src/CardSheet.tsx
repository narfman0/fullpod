import { useEffect } from "react";
import type { CardLookups } from "./Board";
import { CardImage } from "./CardImage";
import { grantedKeywords } from "./keywords";
import { ManaText } from "./ManaText";
import type { BoardCard, Card } from "./types";

/** Press-and-hold reader: full card image + oracle text + live board state. */
export function CardSheet({ card, info, lookups, onClose }: { card: BoardCard; info?: Card; lookups?: CardLookups; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Battlefield permanents carry the engine's current rules text (which
  // reflects modifications); hand cards fall back to printed oracle text.
  const rules = card.rules?.length ? card.rules : info?.oracle_text ? info.oracle_text.split("\n") : [];
  const counters = card.counters ? Object.entries(card.counters) : [];
  const flags = [
    card.tapped && "Tapped",
    card.summoning_sick && "Summoning sick",
    card.token && "Token",
    card.face_down && "Face down",
    card.copy && "Copy",
    card.owner && `Owned by ${card.owner}`,
  ].filter(Boolean) as string[];
  const nameOf = (id: string) => lookups?.byId?.(id)?.name ?? "another card";
  const granted = grantedKeywords(card, info?.oracle_text);

  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={card.name}>
        <div className="sheet-grip" />
        <div className="sheet-body">
          <CardImage src={info?.image} name={card.name} size="large" />
          <div className="sheet-text">
            <div className="sheet-title">
              <span className="sheet-name">{card.name}</span>
              <span className="sheet-cost"><ManaText text={card.mana_cost ?? info?.mana_cost ?? ""} /></span>
            </div>
            <div className="muted sheet-type">{info?.type_line ?? ""}</div>
            {(card.power || card.toughness) && (
              <div className="sheet-pt">
                {card.power}/{card.toughness}
                {card.loyalty !== undefined && ` · loyalty ${card.loyalty}`}
              </div>
            )}
            {card.loyalty !== undefined && !(card.power || card.toughness) && <div className="sheet-pt">Loyalty {card.loyalty}</div>}
            {flags.length > 0 && <div className="sheet-flags">{flags.join(" · ")}</div>}
            {counters.length > 0 && (
              <div className="sheet-flags">{counters.map(([k, v]) => `${v} ${k}`).join(", ")} counters</div>
            )}
            {granted.length > 0 && <div className="sheet-granted">Granted: {granted.join(", ")}</div>}
            {card.attachments && card.attachments.length > 0 && (
              <div className="sheet-granted">Attached: {card.attachments.map(nameOf).join(", ")}</div>
            )}
            {card.attached_to && <div className="sheet-granted">Attached to {nameOf(card.attached_to)}</div>}
            <div className="sheet-rules">
              {rules.map((line, i) => (
                <p key={i}><ManaText text={line} /></p>
              ))}
              {rules.length === 0 && <p className="muted">No rules text.</p>}
            </div>
            {card.original_card && <div className="muted">Originally: {card.original_card}</div>}
          </div>
        </div>
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
