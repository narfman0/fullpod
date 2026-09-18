// Motion (docs/board-ui.md "Motion"): rects of every anchored element after
// each render; when a board arrives with moves, the previous render's rects
// are the "from" and this one's the "to". Read-only on the DOM; never diffs
// boards. Returns the root to measure under and the life ticks to draw.
import { useLayoutEffect, useRef, useState } from "react";
import type { ImageLookup } from "../Board";
import { captureRects, lifeChanges, playAttacks, playMoves, type Move, type Rects } from "../motion";
import type { BoardPlayer, GameEvent } from "../types";

export function useBoardMotion({
  lastBoardEvent,
  board,
  motionOn,
  imageFor,
}: {
  lastBoardEvent: GameEvent | null;
  board: BoardPlayer[] | null;
  motionOn: boolean;
  imageFor: ImageLookup;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  const rectsRef = useRef<Rects>(new Map());
  const prevBoardRef = useRef<BoardPlayer[] | null>(null);
  const prevCombatRef = useRef<string>("");
  const [lifeTicks, setLifeTicks] = useState<Map<string, number>>(new Map());
  const seenBoardSeq = useRef<number>(-1);
  useLayoutEffect(() => {
    const before = rectsRef.current;
    const after = captureRects(rootRef.current);
    rectsRef.current = after;
    const ev = lastBoardEvent;
    if (!ev || ev.seq === seenBoardSeq.current) return;
    seenBoardSeq.current = ev.seq;
    const prev = prevBoardRef.current;
    prevBoardRef.current = board;
    if (!motionOn || !prev) return;
    const moves = (ev.data.moves as Move[] | undefined) ?? [];
    // A move only carries a name (no power/toughness), so a token's animated
    // thumbnail resolves by name alone — as good as the old by-name-only
    // lookup ever was here (`docs/decks.md "Token art"` covers the resolved board art).
    if (moves.length) playMoves(moves, before, after, (name) => imageFor({ name }));
    const combat = (ev.data.combat as { attackers?: { id?: string }[]; defending?: string }[] | undefined) ?? [];
    const attackers = combat.flatMap((g) => (g.attackers ?? []).filter((a) => a.id).map((a) => ({ id: a.id as string, defending: g.defending })));
    // Attacks animate once, when they appear (the previous board had none).
    const prevCombat = prevCombatRef.current;
    prevCombatRef.current = attackers.map((a) => a.id).join(",");
    if (attackers.length && !prevCombat) playAttacks(attackers, rootRef.current, after);
    const ticks = lifeChanges(prev, board);
    if (ticks.size) {
      setLifeTicks(ticks);
      window.setTimeout(() => setLifeTicks(new Map()), 700);
    }
  });
  return { rootRef, lifeTicks };
}
