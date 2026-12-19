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

  // Joining a game replays its whole record, a new board every few
  // milliseconds: each one asked again for every name not yet answered and
  // dropped the answers the next board overtook, thousands of requests on a
  // rejoin (seen against fullpod-dev's recorded games, 2026-12-18).
  it("asks for a name once while its answer is on the way, however many boards arrive", async () => {
    let answer: (c: Card) => void = () => {};
    vi.mocked(api.getCardByName).mockImplementation((name: string) =>
      name === "Forest" ? new Promise<Card>((r) => (answer = r)) : Promise.reject(new Error("404: not a card")),
    );
    const { result, rerender } = renderHook(({ b }) => useCardReader({ board: b, stackItems: [] }), { initialProps: { b: board } });
    for (let i = 0; i < 20; i++) rerender({ b: board.map((p) => ({ ...p })) });
    // The log's mentions ask through the same lookup.
    void result.current.mentionCtx.ensure("Forest");
    answer(forest);
    await waitFor(() => expect(result.current.cards.get("Forest")).toBe(forest));
    expect(vi.mocked(api.getCardByName).mock.calls.filter(([n]) => n === "Forest")).toHaveLength(1);
  });

  // The browser refuses a request when too many are waiting ("Failed to
  // fetch"), which says nothing about the name: remembered as a miss, a real
  // card had no image or text until the page was reloaded.
  it("asks again for a card whose lookup failed, and shows it", async () => {
    let fail = true;
    vi.mocked(api.getCardByName).mockImplementation(async (name: string) => {
      if (name !== "Forest") throw new Error("404: not a card");
      if (fail) throw new TypeError("Failed to fetch");
      return forest;
    });
    const { result, rerender } = renderHook(({ b }) => useCardReader({ board: b, stackItems: [] }), { initialProps: { b: board } });
    await waitFor(() => expect(api.getCardByName).toHaveBeenCalledWith("Forest"));
    await new Promise((r) => setTimeout(r, 0));
    fail = false;
    rerender({ b: board.map((p) => ({ ...p })) });
    await waitFor(() => expect(result.current.cards.get("Forest")).toBe(forest));
  });
});
