import { useEffect } from "react";
import type { CardLookups } from "./Board";
import { CardImage } from "./CardImage";
import { counterList, counterTone } from "./counters";
import { grantedKeywords } from "./keywords";
import { ManaText } from "./ManaText";
import type { BoardCard, BoardPlayer, Card } from "./types";

interface DetailProps {
  card: BoardCard;
  info?: Card;
  lookups?: CardLookups;
  /** The live board, so the detail can name the controller's own counters. */
  board?: BoardPlayer[] | null;
}

/** Full card image + oracle text + live board state: the body of the reader
 *  sheet and of the desktop hover peek. */
export function CardDetail({ card, info, lookups, board }: DetailProps) {
  // Battlefield permanents carry the engine's current rules text (which
  // reflects modifications); hand cards fall back to printed oracle text.
  const live = card.rules?.length ? true : false;
  const rules = card.rules?.length ? card.rules : info?.oracle_text ? info.oracle_text.split("\n") : [];
  const counters = counterList(card.counters);
  // Experience is a PLAYER counter, so it never lands on the card — but a
  // commander is where people look for it (Meren). Echo the controller's, by
  // finding whose battlefield this permanent is on.
  const controller = card.id ? board?.find((p) => (p.battlefield ?? []).some((c) => c.id === card.id)) : undefined;
  const isCommander = !!controller?.commanders?.some((c) => (typeof c === "string" ? c : c.name) === card.name);
  const xp = isCommander ? counterList(controller?.counters).filter(([n]) => n.toLowerCase() === "experience") : [];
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
          <div className="sheet-counters">
            {counters.map(([name, n]) => (
              <span key={name} className={`ctr-chip ctr-${counterTone(name)}`}>
                {name} ×{n}
              </span>
            ))}
          </div>
        )}
        {xp.map(([, n]) => (
          <div key="xp" className="sheet-counters">
            <span className={`ctr-chip ctr-${counterTone("experience")}`}>{controller?.is_you ? "Your" : `${controller?.name}'s`} experience ×{n}</span>
            <span className="muted sheet-hint">a player counter, not on the card</span>
          </div>
        ))}
        {granted.length > 0 && <div className="sheet-granted">Granted: {granted.join(", ")}</div>}
        {card.attachments && card.attachments.length > 0 && (
          <div className="sheet-granted">Attached: {card.attachments.map(nameOf).join(", ")}</div>
        )}
        {card.attached_to && <div className="sheet-granted">Attached to {nameOf(card.attached_to)}</div>}
        <div className="sheet-rules">
          {rules.length > 0 && (
            <div className="rules-src muted">
              {live ? (card.modified ? "Current rules (modified)" : "Current rules") : "Printed text"}
            </div>
          )}
          {rules.map((line, i) => (
            <p key={i}><ManaText text={line} /></p>
          ))}
          {rules.length === 0 && <p className="muted">No rules text.</p>}
        </div>
        {card.original_card && <div className="muted">Originally: {card.original_card}</div>}
      </div>
    </div>
  );
}

/** Press-and-hold reader: the detail in a modal sheet. */
export function CardSheet({ card, info, lookups, board, onClose }: DetailProps & { onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={card.name}>
        <div className="sheet-grip" />
        <CardDetail card={card} info={info} lookups={lookups} board={board} />
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
