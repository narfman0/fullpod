import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { Lobby } from "./Lobby";
import { quietApi } from "./test/api";

vi.mock("./api");

beforeEach(() => quietApi(api));

function openLobby() {
  render(<Lobby playerName="Tester" setPlayerName={() => {}} onNewGame={() => {}} onEdit={() => {}} onView={() => {}} onNew={() => {}} />);
}

const selected = () => screen.getAllByRole("tab").filter((t) => t.getAttribute("aria-selected") === "true").map((t) => t.textContent);

// "AI opponents" became a section of Decks (2026-09-19): the old tab's link
// and the old tab remembered in a browser both land there (docs/board-ui.md).
describe("Lobby tab mapping", () => {
  it("opens an old #ai link on Decks, and the address says #decks", () => {
    window.history.replaceState(null, "", "/#ai");
    openLobby();
    expect(selected()).toEqual(["Decks"]);
    expect(window.location.hash).toBe("#decks");
  });

  it("opens a stale saved ai tab on Decks", () => {
    localStorage.setItem("fullpod.lobbyTab", "ai");
    openLobby();
    expect(selected()).toEqual(["Decks"]);
  });

  it("lets the hash win over the saved tab", () => {
    localStorage.setItem("fullpod.lobbyTab", "people");
    window.history.replaceState(null, "", "/#history");
    openLobby();
    expect(selected()).toEqual(["History"]);
  });

  it("opens Play when neither names a tab", () => {
    localStorage.setItem("fullpod.lobbyTab", "nonsense");
    window.history.replaceState(null, "", "/#nowhere");
    openLobby();
    expect(selected()).toEqual(["Play"]);
  });
});
