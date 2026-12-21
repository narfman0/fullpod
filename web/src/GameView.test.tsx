import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { GameView } from "./GameView";
import { rematchFrom } from "./game/outcome";
import { quietApi } from "./test/api";
import type { GameEvent } from "./types";

vi.mock("./api");

// A duel the stream has finished: tester (seat "You") against a CPU seat.
const TESTER = "tester";
const SKRELV = "Skrelv, Defector Mite (CPU)";
let seq = 0;
const ev = (type: string, data: Record<string, unknown>, seat?: string): GameEvent => ({ seq: ++seq, ts: seq, type, data, ...(seat ? { seat } : {}) });

function record(finished: Record<string, unknown>): GameEvent[] {
  seq = 0;
  return [
    ev("game.created", {
      players: ["You", "AI-1"],
      seat_labels: { You: TESTER, "AI-1": SKRELV },
      seat_users: { You: "You-1", "AI-1": "CPU1-1" },
      human_seats: ["You"],
      cpu_seats: ["AI-1"],
      visibility: "private",
      rules: { free_mulligans: 1, starting_player: "you", chat: true, cpu_speed: "quick" },
    }),
    ev("seat.joined", { deck: "My Elves" }, "You"),
    ev("seat.joined", { deck: "Skrelv Poison", ai_deck_id: "b3-skrelv", cpu: true }, "AI-1"),
    ev("engine.message", { text: `— Turn 1 (${TESTER}) —` }),
    ev(
      "board.state",
      {
        board: [
          { name: TESTER, seat: "You", life: 40, is_you: true, turn_order: 0 },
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
    sendRepeat: vi.fn(),
    sendStopRepeat: vi.fn(),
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
    socket(record({ result: `Winner: ${TESTER}`, winner: TESTER }));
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
    socket(record({ result: `Winner: ${TESTER}`, winner: TESTER }), null);
    render(<GameView {...props} />);
    expect(screen.getByRole("dialog")).toHaveTextContent(`${TESTER} won`);
    const actions = [...screen.getByRole("dialog").querySelectorAll(".game-over-actions button")].map((b) => b.textContent);
    expect(actions).toEqual(["Replay", "← Lobby"]);
  });

  it("stays closed once dismissed, and the strip brings it back", () => {
    const events = record({ result: `Winner: ${TESTER}`, winner: TESTER });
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
    const events = record({ result: `Winner: ${TESTER}`, winner: TESTER });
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

// #91: the loop banner's "Repeat ×N", and the Stop while the driver gives it.
describe("the loop banner's repeat", () => {
  const STEPS = ["Basalt Monolith (activate)", "{T}: Add {C}{C}{C}.", "Basalt Monolith (activate)", "Pay with Colorless ×3"];
  const sent = () => api.useGameSocket("abc123abc123");
  const live = (...more: GameEvent[]) => [...record({}).slice(0, -1), ...more];
  const banner = () => ev("loop.detected", { key_label: "Basalt Monolith", repeats: 4 }, "You");
  const offer = () => ev("loop.repeatable", { steps: STEPS }, "You");
  const question = () =>
    ev("decision.requested", { request_id: "q1", kind: "priority", message: "Play spells and abilities", options: [{ id: "idx:0", label: "Basalt Monolith (activate)" }, { id: "no", label: "Pass / decline" }] }, "You");

  it("is not offered until the server has the round", () => {
    socket(live(banner(), question()));
    render(<GameView {...props} />);
    expect(screen.getByText(/Looks like you've gone infinite/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Repeat" })).toBeNull();
  });

  it("sends the count it is given, and nothing for a count past what one repeat may ask for", () => {
    socket(live(banner(), offer(), question()));
    render(<GameView {...props} />);
    const repeat = screen.getByRole("button", { name: "Repeat" });
    const times = screen.getByLabelText("How many more times");
    expect(repeat.closest("form")).toHaveAttribute("title", expect.stringContaining(STEPS.join(" → ")));
    fireEvent.click(repeat);
    expect(sent().sendRepeat).toHaveBeenLastCalledWith(10);
    fireEvent.change(times, { target: { value: "25" } });
    fireEvent.click(repeat);
    expect(sent().sendRepeat).toHaveBeenLastCalledWith(25);
    // Over the field's max the form does not submit (the browser says why).
    fireEvent.change(times, { target: { value: "5000" } });
    fireEvent.click(repeat);
    expect(sent().sendRepeat).toHaveBeenCalledTimes(2);
  });

  it("waits for a question to answer", () => {
    socket(live(banner(), offer()));
    render(<GameView {...props} />);
    expect(screen.getByRole("button", { name: "Repeat" })).toBeDisabled();
  });

  it("gives way to Repeating… and its Stop while the driver is at it", () => {
    const armed = ev("engine.message", { text: "Repeating the Basalt Monolith loop ×10", repeat: { times: 10, steps: STEPS } }, "You");
    socket(live(banner(), offer(), armed));
    render(<GameView {...props} />);
    expect(screen.queryByRole("button", { name: "Repeat" })).toBeNull();
    expect(document.querySelector(".waiting-bar")).toHaveTextContent("Repeating the Basalt Monolith loop ×10…");
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(sent().sendStopRepeat).toHaveBeenCalled();
  });
});

// #93: what this seat looked at, in the tray while the server sends it and in its own log.
describe("a look at cards", () => {
  const live = (...more: GameEvent[]) => [...record({}).slice(0, -1), ...more];
  const PILE = { name: "Kinnan, Bonder Prodigy", cards: [{ name: "Island", id: "p11" }, { name: "Sol Ring", id: "p12" }] };
  const players = (life: number) => [
    { name: TESTER, seat: "You", life, is_you: true, turn_order: 0 },
    { name: SKRELV, seat: "AI-1", life: 40, turn_order: 1 },
  ];
  const board = (life: number, piles?: unknown[]) => ev("board.state", { board: players(life), ...(piles ? { looked_at: piles } : {}) }, "You");
  const tray = () => [...document.querySelectorAll(".reveal-pile")].map((p) => `${p.querySelector(".reveal-name")?.textContent} [${p.querySelectorAll(".reveal-card").length}]`);

  it("draws a pile once while consecutive boards carry it, and drops it at the board without it", () => {
    const first = live(board(40, [PILE]));
    socket(first);
    const { rerender } = render(<GameView {...props} />);
    expect(tray()).toEqual(["Looked at: Kinnan, Bonder Prodigy [2]"]);
    // The engine keeps the pile on the next boards: still one pile, not one per board.
    const kept = [...first, board(39, [PILE]), board(38, [PILE])];
    socket(kept);
    rerender(<GameView {...props} />);
    expect(tray()).toEqual(["Looked at: Kinnan, Bonder Prodigy [2]"]);
    // A second look before the seat acts is a second pile beside it.
    const two = [...kept, board(38, [PILE, { name: "Scry", cards: [{ name: "Forest", id: "p13" }] }])];
    socket(two);
    rerender(<GameView {...props} />);
    expect(tray()).toEqual(["Looked at: Kinnan, Bonder Prodigy [2]", "Looked at: Scry [1]"]);
    // Another seat's board never clears it; this seat's board without the piles does.
    const other = [...two, ev("board.state", { board: players(38) }, "P2")];
    socket(other);
    rerender(<GameView {...props} />);
    expect(tray()).toHaveLength(2);
    socket([...other, board(38)]);
    rerender(<GameView {...props} />);
    expect(tray()).toEqual([]);
  });

  const LOOK = "You look at: Island, Sol Ring (Kinnan, Bonder Prodigy)";
  const logText = () => document.querySelector(".log")?.textContent ?? "";

  it("is in the looking seat's log", () => {
    socket(live(ev("engine.message", { text: LOOK, private: true }, "You")));
    render(<GameView {...props} />);
    expect(logText()).toContain(LOOK);
  });

  it("is left out of another seat's log and a spectator's", () => {
    const events = live(ev("engine.message", { text: LOOK, private: true }, "P2"), ev("engine.message", { text: "Engine rejected that: no mana" }, "P2"));
    for (const viewer of ["You", null]) {
      socket(events, viewer);
      const { unmount } = render(<GameView {...props} />);
      expect(logText()).toContain("Engine rejected that: no mana");
      expect(logText()).not.toContain("Sol Ring");
      unmount();
    }
  });
});

// #113: another person's pick at a table is hidden on the stream (games.redact).
describe("another person's decision", () => {
  const live = (...more: GameEvent[]) => [...record({}).slice(0, -1), ...more];
  const logText = () => document.querySelector(".log")?.textContent ?? "";

  it("is no log line when the server hid it, and your own still is", () => {
    socket(live(ev("decision.taken", { request_id: "r1", hidden: true }, "P2"), ev("decision.taken", { request_id: "r2", choice: "t1", label: "Island" }, "You")));
    render(<GameView {...props} />);
    expect(logText()).toContain(`${TESTER} → Island`);
    expect(logText()).not.toContain("undefined");
  });
});

// #94: the engine refused the pick and asked again — the prompt says why.
describe("a refused target", () => {
  const live = (...more: GameEvent[]) => [...record({}).slice(0, -1), ...more];
  const REASON = "Ground Seal: Cards in graveyards can't be the targets of spells or abilities.";
  const ask = (kind: string, option: Record<string, unknown>, note?: string) =>
    ev("decision.requested", { request_id: `q${seq}`, kind, message: "Select up to one target", options: [option, { id: "no", label: "Pass / decline" }], ...(note ? { note } : {}) }, "You");
  // Every target prompt is the on-board bar, whatever it targets: a card in a
  // graveyard, a player, a spell on the stack, a permanent.
  const TARGETS: [string, Record<string, unknown>][] = [
    ["a graveyard card", { id: "idx:0", label: "Lidless Gaze", ref: { kind: "target", card: "p41", zone: "graveyard" } }],
    ["a player", { id: "idx:0", label: SKRELV, ref: { kind: "target", player: SKRELV, seat: "AI-1" } }],
    ["a spell on the stack", { id: "idx:0", label: "Counterspell", ref: { kind: "target", card: "s7", zone: "stack" } }],
    ["a permanent", { id: "idx:0", label: "Sol Ring", ref: { kind: "target", card: "p8", zone: "battlefield" } }],
  ];

  it.each(TARGETS)("says why on the bar when the pick was %s", (_what, option) => {
    socket(live(ask("target", option, REASON)));
    render(<GameView {...props} />);
    const said = screen.getByRole("status");
    expect(said).toHaveTextContent(`That target was refused — ${REASON}`);
    expect(said.closest(".action-bar")).not.toBeNull();
    expect(said).toHaveClass("decision-refused");
    // Its own row ahead of the prompt, outside the text whose height is capped.
    expect(said.closest(".action-text")).toBeNull();
    expect(said.compareDocumentPosition(screen.getByText(/Select up to one target/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each(TARGETS)("says nothing when %s was not refused", (_what, option) => {
    socket(live(ask("target", option)));
    render(<GameView {...props} />);
    expect(document.querySelector(".action-bar")).not.toBeNull();
    expect(document.querySelector(".decision-refused")).toBeNull();
  });

  it("says it on the button panel too, for a question that is not on the board", () => {
    socket(live(ask("choice", { id: "idx:0", label: "Lidless Gaze" }, REASON)));
    render(<GameView {...props} />);
    const said = screen.getByRole("status");
    expect(said.closest(".decision")).not.toBeNull();
    expect(said).toHaveTextContent(REASON);
    expect(said).not.toHaveTextContent("That target was refused");
  });

  it("says nothing on the button panel when there is no note", () => {
    socket(live(ask("choice", { id: "idx:0", label: "Lidless Gaze" })));
    render(<GameView {...props} />);
    expect(document.querySelector(".decision")).not.toBeNull();
    expect(document.querySelector(".decision-refused")).toBeNull();
  });

  it("leaves a mana prompt's note the advice it was", () => {
    const advice = "Once Convoke is used, only sources that just tap can pay the rest (no Signets or sacrifices).";
    socket(live(ev("decision.requested", { request_id: "m1", kind: "mana", message: "Pay {7}", cost: "{7}", note: advice, options: [{ id: "no", label: "Cancel" }] }, "You")));
    render(<GameView {...props} />);
    expect(document.querySelector(".decision-refused")).toBeNull();
    expect(screen.getByText(advice, { exact: false })).toHaveClass("muted");
  });
});

// Rejoin and Resume from History open the board with only the game id; the
// deck then comes from the record, or your chosen printings, your deck's
// token art and the rest-of-deck list are gone until the next game.
describe("the deck a board opened without one reads", () => {
  const joinedWith = (mine: Record<string, unknown>) => record({}).slice(0, -1).map((e) => (e.type === "seat.joined" && e.seat === "You" ? { ...e, data: { ...e.data, ...mine } } : e));
  // `quietApi` gives every call an answer but keeps the calls earlier tests made.
  beforeEach(() => {
    vi.mocked(api.getDeck).mockClear();
  });

  it("is the one the record names for your seat", () => {
    socket(joinedWith({ deck_id: "d-elves" }));
    render(<GameView {...props} />);
    expect(api.getDeck).toHaveBeenCalledWith("d-elves");
  });

  it("is the one the board was opened with, when it was", () => {
    socket(joinedWith({ deck_id: "d-elves" }));
    render(<GameView {...props} deckId="d-other" />);
    expect(vi.mocked(api.getDeck).mock.calls).toEqual([["d-other"]]);
  });

  it("is none for a precon seat, and none for someone watching", () => {
    socket(joinedWith({ precon_id: "pc-1" }));
    render(<GameView {...props} />).unmount();
    socket(joinedWith({ deck_id: "d-elves" }), null);
    render(<GameView {...props} />);
    expect(api.getDeck).not.toHaveBeenCalled();
  });
});

describe("rematchFrom", () => {
  it("prefers the setup this tab started the game with", () => {
    const remembered = { mode: "single" as const, seat: { kind: "precon" as const, precon_id: "p1", name: "P1" }, opponents: [{ kind: "precon" as const, precon_id: "p2", name: "P2" }] };
    expect(rematchFrom(record({ winner: TESTER }), { seat: "You", remembered })).toBe(remembered);
  });

  it("picks the same precon again when the record names one, and deals a random seat at random", () => {
    const events = record({ winner: TESTER });
    events[1] = ev("seat.joined", { deck: "Evasive Maneuvers", precon_id: "evasive" }, "You");
    events[2] = ev("seat.joined", { deck: "Animated Army", precon_id: "army", random: true, cpu: true }, "AI-1");
    const setup = rematchFrom(events, { seat: "You" });
    expect(setup.seat).toEqual({ kind: "precon", precon_id: "evasive", name: "Evasive Maneuvers" });
    expect(setup.opponents).toEqual([{ kind: "random", cpu: true }]);
    events[2] = ev("seat.joined", { deck: "Animated Army", precon_id: "army", cpu: true }, "AI-1");
    expect(rematchFrom(events, { seat: "You" }).opponents).toEqual([{ kind: "precon", precon_id: "army", name: "Animated Army", cpu: true }]);
  });

  it("deals a seat an older record does not name at random", () => {
    const events = record({ winner: TESTER });
    events[2] = ev("seat.joined", { deck: "Some Precon", cpu: false }, "AI-1");
    const setup = rematchFrom(events, { seat: "You" });
    expect(setup.seat).toEqual({ kind: "random" });
    expect(setup.opponents).toEqual([{ kind: "random", cpu: true }]);
  });
});
