import { useCallback, useRef } from "react";

const HOLD_MS = 450;
const MOVE_TOLERANCE_PX = 10;

/**
 * Pointer handlers that distinguish a tap from a press-and-hold, without
 * hijacking scrolling: a drag past MOVE_TOLERANCE_PX cancels both. Works for
 * touch and mouse; right-click also counts as a hold (desktop "read card").
 */
export function useLongPress(onTap: (() => void) | undefined, onHold: (() => void) | undefined) {
  const timer = useRef<number | null>(null);
  const origin = useRef<{ x: number; y: number } | null>(null);
  const held = useRef(false);

  const clear = useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);

  const onPointerDown = useCallback(
    (e: React.PointerEvent) => {
      if (e.button !== 0) return;
      held.current = false;
      origin.current = { x: e.clientX, y: e.clientY };
      clear();
      timer.current = window.setTimeout(() => {
        held.current = true;
        timer.current = null;
        onHold?.();
      }, HOLD_MS);
    },
    [clear, onHold],
  );

  const onPointerMove = useCallback(
    (e: React.PointerEvent) => {
      if (!origin.current) return;
      if (Math.hypot(e.clientX - origin.current.x, e.clientY - origin.current.y) > MOVE_TOLERANCE_PX) {
        clear();
        origin.current = null;
      }
    },
    [clear],
  );

  const onPointerUp = useCallback(() => {
    const wasPending = timer.current !== null;
    clear();
    if (wasPending && origin.current && !held.current) onTap?.();
    origin.current = null;
  }, [clear, onTap]);

  const onPointerCancel = useCallback(() => {
    clear();
    origin.current = null;
  }, [clear]);

  const onContextMenu = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      clear();
      origin.current = null;
      onHold?.();
    },
    [clear, onHold],
  );

  return { onPointerDown, onPointerMove, onPointerUp, onPointerCancel, onPointerLeave: onPointerCancel, onContextMenu };
}
