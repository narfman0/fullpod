import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import type { BoardPlayer, Card } from "../types";
import { useCardReader } from "./useCardReader";

vi.mock("../api");

const forest = { name: "Forest", oracle_text: "({T}: Add {G}.)" } as unknown as Card;
const board = [
  { name: "You", seat: "You", battlefield: [{ id: "a", name: "Forest" }, { id: "b", name: "Treasure Token", token: true }] },
] as unknown as BoardPlayer[];

describe("useCardReader", () => {
  beforeEach(() => {
    vi.mocked(api.getCardByName).mockReset();
    vi.mocked(api.getCardByName).mockImplementation(async (name: string) => {
      if (name === "Forest") return forest;
      throw new Error("404: not a card");
    });
    vi.mocked(api.getMe).mockReturnValue(new Promise(() => {}));
    vi.mocked(api.getTokenArt).mockReturnValue(new Promise(() => {}));
  });

  // A name the index answers 404 for (a token) was asked again on every
  // render: the effect re-ran on each new `cards` map, a request loop for as
  // long as the token stayed on the board (seen on fullpod-dev, 2026-10-06).
  it("asks for a name the index doesn't know once, however often it renders", async () => {
    const { result, rerender } = renderHook(({ b }) => useCardReader({ board: b, stackItems: [] }), { initialProps: { b: board } });
    await waitFor(() => expect(result.current.cards.get("Forest")).toBe(forest));
    for (let i = 0; i < 5; i++) rerender({ b: board.map((p) => ({ ...p })) });
    await new Promise((r) => setTimeout(r, 20));
    const asked = vi.mocked(api.getCardByName).mock.calls.map(([n]) => n);
    expect(asked.filter((n) => n === "Treasure Token")).toHaveLength(1);
    expect(asked.filter((n) => n === "Forest")).toHaveLength(1);
  });
});
