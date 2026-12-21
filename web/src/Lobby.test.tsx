import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { Lobby, resumeLabel } from "./Lobby";
import { quietApi } from "./test/api";
import type { GameSummary, Me } from "./types";

vi.mock("./api");

beforeEach(() => quietApi(api));

function openLobby() {
  return render(<Lobby playerName="Tester" setPlayerName={() => {}} onNewGame={() => {}} onEdit={() => {}} onView={() => {}} onNew={() => {}} />);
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

// History's Resume names the saved turn when the last park said which board waits (#25).
describe("resumeLabel", () => {
  it("says the turn of the saved board", () => {
    expect(resumeLabel({ snapshot: true, saved: { seq: 812, turn: 7, bytes: 300000 } })).toBe("Resume · turn 7");
  });

  it("says plain Resume with no board, or no word on one", () => {
    expect(resumeLabel({ snapshot: false, saved: { seq: 812, turn: 7, bytes: 300000 } })).toBe("Resume");
    expect(resumeLabel({ snapshot: true, saved: null })).toBe("Resume");
  });
});

// A list is null until its first response and says so (#85, docs/board-ui.md
// "Loading, empty, failed"): the empty-state line is the server's answer, never
// the default while the request is out.
describe("Lobby lists before their first response", () => {
  it("Decks: loading, then the no-decks line once the lists came back empty", async () => {
    window.history.replaceState(null, "", "/#decks");
    const first = openLobby();
    expect(screen.getByText("Loading your decks…")).toBeInTheDocument();
    expect(screen.queryByText(/No decks yet/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Preconstructed decks" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ New deck" })).toHaveClass("ghost");

    vi.mocked(api.listDecks).mockResolvedValue([]);
    vi.mocked(api.listAIDecks).mockResolvedValue([]);
    vi.mocked(api.listPrecons).mockResolvedValue([]);
    first.unmount();
    openLobby();
    expect(await screen.findByText(/No decks yet/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Preconstructed decks · 0" })).toBeInTheDocument();
    expect(screen.queryByText("Loading your decks…")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ New deck" })).toHaveClass("primary");
  });

  it("Play: loading, then the no-games line", async () => {
    window.history.replaceState(null, "", "/#play");
    const first = openLobby();
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(screen.queryByText(/No games yet/)).not.toBeInTheDocument();

    vi.mocked(api.listGames).mockResolvedValue([]);
    first.unmount();
    openLobby();
    expect(await screen.findByText(/No games yet/)).toBeInTheDocument();
  });

  it("History: loading and no count, then the count and the nothing-yet line", async () => {
    window.history.replaceState(null, "", "/#history");
    const first = openLobby();
    expect(screen.getByRole("heading", { name: "Your games" })).toBeInTheDocument();
    expect(screen.queryByText("Nothing yet.")).not.toBeInTheDocument();

    vi.mocked(api.listGamesPage).mockResolvedValue({ games: [], next: null });
    first.unmount();
    openLobby();
    expect(await screen.findByText("Nothing yet.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Your games · 0" })).toBeInTheDocument();
  });
});

// The box's LLM ledger is the owner's: anyone else's lobby never asks for it
// (the server answers 403), whatever LLM features the account can use (#116).
describe("usage summary", () => {
  const as = (role: string) => {
    vi.mocked(api.getUsage).mockClear();
    return render(
      <Lobby
        me={{ user_id: "u1", name: "", role, plan: "pro", credits: { balance_usd: 1, reserved_usd: 0, month_charged_usd: 0, estimates_usd: { game: 0.06 } } } as unknown as Me}
        features={{ llm: true }}
        playerName=""
        setPlayerName={() => {}}
        onNewGame={() => {}}
        onEdit={() => {}}
        onView={() => {}}
        onNew={() => {}}
      />,
    );
  };

  it("is not fetched for a friend", () => {
    as("friend");
    expect(api.getUsage).not.toHaveBeenCalled();
  });

  it("is fetched for the owner", () => {
    as("owner");
    expect(api.getUsage).toHaveBeenCalled();
  });
});

// A table's guest sees the host's game in their History, but it isn't theirs
// to delete (they hide it) or to spend credit on (#109, #110, docs/api.md):
// the × and "Resume vs AI pilot" are the creator's (and the ×, the owner's).
describe("History actions follow whose game it is", () => {
  const row = (game_id: string, owner: string) =>
    ({
      game_id,
      owner,
      seats: [
        { seat: "You", label: "Host", deck: "Host deck" },
        { seat: "AI-1", label: "Rival", deck: "Their deck" },
      ],
      seat_people: { You: owner },
      cpu_seats: ["AI-1"],
      live: false,
      finished: false,
      aborted: false,
      turns: 3,
      visibility: "public",
      resume: { state: "paused", resumable: true, reason: null, why: "picks up from the saved board" },
      snapshot: true,
      saved: null,
    }) as unknown as GameSummary;

  function openHistory(me: Partial<Me>) {
    window.history.replaceState(null, "", "/#history");
    vi.mocked(api.listGamesPage).mockResolvedValue({ games: [row("mine", "tester-1"), row("hosts", "host-1")], next: null });
    return render(
      <Lobby
        me={me as Me}
        onResume={async () => {}}
        playerName="Tester"
        setPlayerName={() => {}}
        onNewGame={() => {}}
        onEdit={() => {}}
        onView={() => {}}
        onNew={() => {}}
      />,
    );
  }

  it("offers delete and the AI pilot only on the games you created", async () => {
    openHistory({ user_id: "tester-1", role: "friend" });
    await screen.findByRole("heading", { name: "Your games · 2" });
    expect(screen.getAllByTitle("Delete this game's logs")).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Resume vs AI pilot" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Resume" })).toHaveLength(2);
  });

  it("lets the owner delete anyone's game, but not spend their credit", async () => {
    openHistory({ user_id: "owner", role: "owner" });
    await screen.findByRole("heading", { name: "Your games · 2" });
    expect(screen.getAllByTitle("Delete this game's logs")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Resume vs AI pilot" })).not.toBeInTheDocument();
  });
});
