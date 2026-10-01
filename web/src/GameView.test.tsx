import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { GameView } from "./GameView";
import { rematchFrom } from "./game/outcome";
import { quietApi } from "./test/api";
import type { GameEvent } from "./types";

vi.mock("./api");

// A duel the stream has finished: matt (seat "You") against a CPU seat.
const MATT = "matt";
const SKRELV = "Skrelv, Defector Mite (CPU)";
let seq = 0;
const ev = (type: string, data: Record<string, unknown>, seat?: string): GameEvent => ({ seq: ++seq, ts: seq, type, data, ...(seat ? { seat } : {}) });

function record(finished: Record<string, unknown>): GameEvent[] {
  seq = 0;
  return [
    ev("game.created", {
      players: ["You", "AI-1"],
      seat_labels: { You: MATT, "AI-1": SKRELV },
      seat_users: { You: "You-1", "AI-1": "CPU1-1" },
      human_seats: ["You"],
      cpu_seats: ["AI-1"],
      visibility: "private",
      rules: { free_mulligans: 1, starting_player: "you", chat: true, cpu_speed: "quick" },
    }),
    ev("seat.joined", { deck: "My Elves" }, "You"),
    ev("seat.joined", { deck: "Skrelv Poison", ai_deck_id: "b3-skrelv", cpu: true }, "AI-1"),
    ev("engine.message", { text: `— Turn 1 (${MATT}) —` }),
    ev(
      "board.state",
      {
        board: [
          { name: MATT, seat: "You", life: 40, is_you: true, turn_order: 0 },
          { name: SKRELV, seat: "AI-1", life: 0, turn_order: 1 },
        ],
      },
      "You",
    ),
    ev("game.finished", finished),
  ];
}

function socket(events: GameEvent[], mySeat: string | null = "You") {
  vi.mocked(api.useGameSocket).mockReturnValue({
    events,
    connection: "open",
    gone: null,
    recovering: null,
    sendChat: vi.fn(),
    chatRefused: null,
    arrivedSeq: events.length,
    sendDecision: vi.fn(),
    sendError: null,
    sendStops: vi.fn(),
    sendUndo: vi.fn(),
    sendPassUntil: vi.fn(),
    sendStopHolding: vi.fn(),
    sendTakeBack: vi.fn(),
    sendForgetAnswers: vi.fn(),
    mySeat,
    humanSeats: ["You"],
    idleSeatS: 300,
  } as unknown as ReturnType<typeof api.useGameSocket>);
}

const props = { gameId: "abc123abc123", onExit: () => {}, onNewGame: () => {}, onReplay: () => {}, canReview: true };

beforeEach(() => quietApi(api));
afterEach(() => sessionStorage.clear());

describe("the game-over popup", () => {
  it("says You won when the winner is the viewer's seat", () => {
    socket(record({ result: `Winner: ${MATT}`, winner: MATT }));
    render(<GameView {...props} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("You won");
    for (const name of ["Play again", "View board", "Replay", /^Review/, "← Lobby"]) expect(within(dialog).getByRole("button", { name })).toBeInTheDocument();
  });

  it("names another seat that won", () => {
    socket(record({ result: `Winner: ${SKRELV}`, winner: SKRELV }));
    render(<GameView {...props} />);
    expect(screen.getByRole("dialog")).toHaveTextContent(`${SKRELV} won`);
    expect(screen.getByRole("dialog")).not.toHaveTextContent("You won");
  });

  it("says why an aborted game ended, with only Replay, Play again and Lobby", () => {
    socket(record({ result: "The engine stopped: out of memory", aborted: true }));
    render(<GameView {...props} />);
    expect(screen.getByRole("heading", { name: "The engine stopped: out of memory" })).toBeInTheDocument();
    const actions = [...screen.getByRole("dialog").querySelectorAll(".game-over-actions button")].map((b) => b.textContent);
    expect(actions).toEqual(["Play again", "Replay", "← Lobby"]);
  });

  it("gives a spectator the winner's name with Replay and Lobby only", () => {
    socket(record({ result: `Winner: ${MATT}`, winner: MATT }), null);
    render(<GameView {...props} />);
    expect(screen.getByRole("dialog")).toHaveTextContent(`${MATT} won`);
    const actions = [...screen.getByRole("dialog").querySelectorAll(".game-over-actions button")].map((b) => b.textContent);
    expect(actions).toEqual(["Replay", "← Lobby"]);
  });

  it("stays closed once dismissed, and the strip brings it back", () => {
    const events = record({ result: `Winner: ${MATT}`, winner: MATT });
    socket(events);
    const { rerender, unmount } = render(<GameView {...props} />);
    act(() => {
      fireEvent.keyDown(window, { key: "Escape" });
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    // A new event arrives (chat after the game): no popup again.
    socket([...events, ev("chat.message", { name: "Skrelv", text: "gg" }, "AI-1")]);
    rerender(<GameView {...props} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    // Nor on a remount in the same tab (a reload).
    unmount();
    render(<GameView {...props} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show result" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("You won");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Play again hands the wizard the same table", () => {
    const onNewGame = vi.fn();
    const events = record({ result: `Winner: ${MATT}`, winner: MATT });
    socket(events);
    render(<GameView {...props} deckId="d-elves" onNewGame={onNewGame} />);
    fireEvent.click(screen.getByRole("button", { name: "Play again" }));
    expect(onNewGame).toHaveBeenCalledWith({
      mode: "single",
      seat: { kind: "deck", deck_id: "d-elves", name: "My Elves" },
      opponents: [{ kind: "ai_deck", deck_id: "b3-skrelv", name: "Skrelv Poison", cpu: true }],
      visibility: "private",
      rules: { free_mulligans: 1, starting_player: "you", chat: true, cpu_speed: "quick" },
    });
  });
});

describe("rematchFrom", () => {
  it("prefers the setup this tab started the game with", () => {
    const remembered = { mode: "single" as const, seat: { kind: "precon" as const, precon_id: "p1", name: "P1" }, opponents: [{ kind: "precon" as const, precon_id: "p2", name: "P2" }] };
    expect(rematchFrom(record({ winner: MATT }), { seat: "You", remembered })).toBe(remembered);
  });

  it("picks the same precon again when the record names one, and deals a random seat at random", () => {
    const events = record({ winner: MATT });
    events[1] = ev("seat.joined", { deck: "Evasive Maneuvers", precon_id: "evasive" }, "You");
    events[2] = ev("seat.joined", { deck: "Animated Army", precon_id: "army", random: true, cpu: true }, "AI-1");
    const setup = rematchFrom(events, { seat: "You" });
    expect(setup.seat).toEqual({ kind: "precon", precon_id: "evasive", name: "Evasive Maneuvers" });
    expect(setup.opponents).toEqual([{ kind: "random", cpu: true }]);
    events[2] = ev("seat.joined", { deck: "Animated Army", precon_id: "army", cpu: true }, "AI-1");
    expect(rematchFrom(events, { seat: "You" }).opponents).toEqual([{ kind: "precon", precon_id: "army", name: "Animated Army", cpu: true }]);
  });

  it("deals a seat an older record does not name at random", () => {
    const events = record({ winner: MATT });
    events[2] = ev("seat.joined", { deck: "Some Precon", cpu: false }, "AI-1");
    const setup = rematchFrom(events, { seat: "You" });
    expect(setup.seat).toEqual({ kind: "random" });
    expect(setup.opponents).toEqual([{ kind: "random", cpu: true }]);
  });
});
