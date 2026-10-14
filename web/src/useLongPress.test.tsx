import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLongPress } from "./useLongPress";

function Pressable({ onHold }: { onHold: () => void }) {
  return <div {...useLongPress(undefined, onHold)}>card</div>;
}

// A hold opens the card sheet under the finger; Android's own long-press
// then lands on the sheet and selects its text.
describe("a hold", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("swallows the phone's own long-press until the finger lifts", () => {
    const onHold = vi.fn();
    render(<Pressable onHold={onHold} />);
    const card = screen.getByText("card");
    fireEvent.pointerDown(card, { button: 0, clientX: 5, clientY: 5 });
    act(() => vi.advanceTimersByTime(500));
    expect(onHold).toHaveBeenCalledTimes(1);

    expect(fireEvent.contextMenu(document.body)).toBe(false); // cancelled
    expect(fireEvent(document.body, new Event("selectstart", { bubbles: true, cancelable: true }))).toBe(false);
    expect(fireEvent.contextMenu(card)).toBe(false);
    expect(onHold).toHaveBeenCalledTimes(1); // and it doesn't open the sheet twice

    fireEvent.pointerUp(card);
    expect(fireEvent.contextMenu(document.body)).toBe(true);
    expect(fireEvent(document.body, new Event("selectstart", { bubbles: true, cancelable: true }))).toBe(true);
  });
});
