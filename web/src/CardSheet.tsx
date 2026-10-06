import { useEffect, useState } from "react";
import type { CardLookups } from "./Board";
import { CardImage } from "./CardImage";
import { counterList, counterTone } from "./counters";
import { faceDownNote, printedName } from "./faceDown";
import { grantedKeywords } from "./keywords";
import { ptChange } from "./pt";
import { ManaText } from "./ManaText";
import { RulesText } from "./RulesText";
import type { BoardCard, BoardPlayer, Card, TokenArt, TokenArtChoice, TokenPrint } from "./types";

/** A token's resolved art (`useCardReader.tokenArtFor`): the signature + every
 *  known print, and whichever deck/player override is currently in effect
 *  (`docs/decks.md "Token art"`). */
export interface TokenArtInfo {
  art: TokenArt;
  deckChoice?: TokenArtChoice;
  myChoice?: TokenArtChoice;
}

interface DetailProps {
  card: BoardCard;
  info?: Card;
  /** The image the board shows for this card (`useCardReader.imageOf`: the
   *  owner's chosen printing, a token's chosen art). Without it the detail
   *  falls back to the card cache's default printing. */
  image?: string;
  lookups?: CardLookups;
  /** The live board, so the detail can name the controller's own counters. */
  board?: BoardPlayer[] | null;
  /** Only for a token/copy (`card.token`): its resolved art, read-only here —
   *  the picker (`onSetTokenArt`) is `CardSheet`-only, not the hover peek. */
  tokenArt?: TokenArtInfo;
  /** Why the board dims this card right now (`useDecision.whyDimmed`: a
   *  blocker with no legal attacker), so the per-creature answer the bar
   *  no longer lists is one tap away. */
  dimmed?: string;
  /** A finished game's record (the replay), where every seat's cards are
   *  shown: a face-down card's note says "its controller", not "you". */
  record?: boolean;
}

function tokenImage(tokenArt?: TokenArtInfo): string | undefined {
  return tokenArt && (tokenArt.deckChoice?.image ?? tokenArt.myChoice?.image ?? tokenArt.art.default?.image);
}

/** Full card image + oracle text + live board state: the body of the reader
 *  sheet and of the desktop hover peek. */
export function CardDetail({ card, info, image, lookups, board, tokenArt, dimmed, record }: DetailProps) {
  // A card carries the engine's current rules text only where it differs
  // from the printed card or the index can't name it (a modified permanent,
  // an opponent's nobody vouched for, a token, a split card: `board_text`,
  // #78); everything else reads the printed text from the card index.
  const live = card.rules?.length ? true : false;
  const rules = card.rules?.length ? card.rules : info?.oracle_text ? info.oracle_text.split("\n") : [];
  // A face-down card of yours (#83): `info` is the printed card it is
  // (`printedName`), whose text a face-down permanent's current rules hide.
  const faceUp = live && card.printed_name && info?.oracle_text ? info.oracle_text.split("\n") : [];
  const faceDown = faceDownNote(card, record);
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
    card.face_down && !faceDown && "Face down",
    card.copy && "Copy",
    card.owner && `Owned by ${card.owner}`,
  ].filter(Boolean) as string[];
  const nameOf = (id: string) => lookups?.byId?.(id)?.name ?? "another card";
  const granted = grantedKeywords(card, info?.oracle_text);
  const pt = ptChange(card);

  return (
    <div className="sheet-body">
      <CardImage src={image ?? info?.image ?? tokenImage(tokenArt)} name={printedName(card)} size="large" />
      <div className="sheet-text">
        <div className="sheet-title">
          <span className="sheet-name">{printedName(card)}</span>
          <span className="sheet-cost"><ManaText text={card.mana_cost ?? info?.mana_cost ?? ""} /></span>
        </div>
        <div className="muted sheet-type">{info?.type_line ?? ""}</div>
        {(card.power || card.toughness) && (
          <div className={pt ? `sheet-pt sheet-pt-${pt.tone}` : "sheet-pt"}>
            {card.power}/{card.toughness}
            {card.loyalty !== undefined && ` · loyalty ${card.loyalty}`}
            {pt && <span className="sheet-printed">Printed {pt.printed}</span>}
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
        {card.attached_to && <div className="sheet-granted">Attached to {nameOf(card.attached_to)}{card.controller ? ` — ${card.controller}'s` : ""}</div>}
        {card.attached_to_player && <div className="sheet-granted">Attached to {card.attached_to_player}</div>}
        {card.damage !== undefined && card.damage > 0 && <div className="sheet-granted">Damage marked this turn: {card.damage}</div>}
        {card.phased_out && <div className="sheet-granted">Phased out — absent until its controller's next untap step</div>}
        {card.x !== undefined && <div className="sheet-granted">Cast with X = {card.x}</div>}
        {faceDown && <div className="sheet-granted">{faceDown}</div>}
        <div className="sheet-rules">
          {rules.length > 0 && (
            <div className="rules-src muted">
              {live ? (card.modified ? "Current rules (modified)" : "Current rules") : "Printed text"}
            </div>
          )}
          {rules.map((line, i) => (
            <p key={i}><RulesText text={line} /></p>
          ))}
          {rules.length === 0 && <p className="muted">No rules text.</p>}
        </div>
        {faceUp.length > 0 && (
          <div className="sheet-rules">
            <div className="rules-src muted">Printed text (face up)</div>
            {faceUp.map((line, i) => (
              <p key={i}><RulesText text={line} /></p>
            ))}
          </div>
        )}
        {card.not_playable && (
          <p className="sheet-unlit">
            Can't activate now: <ManaText text={card.not_playable.reason} />
            {card.not_playable.ability && <span className="unlit-ability"> ({card.not_playable.ability})</span>}
          </p>
        )}
        {dimmed && <p className="sheet-unlit">{dimmed.charAt(0).toUpperCase() + dimmed.slice(1)}</p>}
        {card.hints && card.hints.length > 0 && (
          <div className="sheet-hints">
            {card.hints.map((h, i) => (
              <p key={i} className={`hint hint-${h.kind ?? "info"}`}><ManaText text={h.text} /></p>
            ))}
          </div>
        )}
        {card.original_card && <div className="muted">Originally: {card.original_card}</div>}
      </div>
    </div>
  );
}

/** Choose this token's art: system default (oldest Scryfall print) or any
 *  other print, saved as your standing default or (when this game has your
 *  own deck) that deck's own override — the deck wins over the default
 *  (`docs/decks.md "Token art"`). Only in the sheet: a deliberate hold, never the
 *  hover peek. */
function TokenArtPicker({
  tokenArt,
  canSetDeckArt,
  onSetTokenArt,
}: {
  tokenArt: TokenArtInfo;
  canSetDeckArt?: boolean;
  onSetTokenArt: (signature: string, choice: TokenArtChoice | null, scope: "deck" | "me") => void;
}) {
  const [scope, setScope] = useState<"me" | "deck">("me");
  const { art, deckChoice, myChoice } = tokenArt;
  if (!art.prints.length) return <p className="muted sheet-hint">No printed art known for this token.</p>;
  const active = scope === "deck" ? deckChoice : myChoice;
  const isActive = (p: TokenPrint) => active?.set === p.set && active?.collector_number === p.collector_number;
  const pick = (p: TokenPrint) =>
    onSetTokenArt(art.signature, { set: p.set, collector_number: p.collector_number, image: p.image, image_small: p.image_small }, scope);
  return (
    <div className="sheet-token-art">
      <div className="sheet-token-art-head">
        <span className="muted">Token art</span>
        {canSetDeckArt && (
          <div className="sheet-token-art-scope" role="tablist">
            <button type="button" role="tab" aria-selected={scope === "me"} className={scope === "me" ? "on" : ""} onClick={() => setScope("me")}>
              My default
            </button>
            <button type="button" role="tab" aria-selected={scope === "deck"} className={scope === "deck" ? "on" : ""} onClick={() => setScope("deck")}>
              This deck
            </button>
          </div>
        )}
      </div>
      <div className="sheet-token-art-grid">
        {art.prints.map((p) => (
          <button key={`${p.set}-${p.collector_number}`} type="button" className={`sheet-token-art-thumb ${isActive(p) ? "on" : ""}`} title={`${p.set_name} (${p.set})`} onClick={() => pick(p)}>
            <img src={p.image_small || p.image} alt={`${p.set_name} printing`} loading="lazy" />
          </button>
        ))}
      </div>
      {active && (
        <button type="button" className="sheet-token-art-clear" onClick={() => onSetTokenArt(art.signature, null, scope)}>
          Use default art
        </button>
      )}
    </div>
  );
}

/** Press-and-hold reader: the detail in a modal sheet. */
export function CardSheet({
  card,
  info,
  image,
  lookups,
  board,
  tokenArt,
  dimmed,
  record,
  canSetDeckArt,
  onSetTokenArt,
  onClose,
}: DetailProps & { canSetDeckArt?: boolean; onSetTokenArt?: (signature: string, choice: TokenArtChoice | null, scope: "deck" | "me") => void; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={card.name}>
        <div className="sheet-grip" />
        <CardDetail card={card} info={info} image={image} lookups={lookups} board={board} tokenArt={tokenArt} dimmed={dimmed} record={record} />
        {card.token && tokenArt && onSetTokenArt && <TokenArtPicker tokenArt={tokenArt} canSetDeckArt={canSetDeckArt} onSetTokenArt={onSetTokenArt} />}
        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
