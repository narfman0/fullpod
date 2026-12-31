"""The human seats' loop: ask the engine for this seat's next decision,
auto-pass the trivial windows, route the rest to the browser through the
DecisionRouter, send the answer back, and say what the engine said about it.
One coroutine per human seat; the game is over when any of them sees it.

The driver (`xmage_game.py`) owns the socket and the seats; these functions
take it as their first argument (the file split of 2026-09-17,
`docs/server-layout.md`)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import re
from typing import TYPE_CHECKING

from fullpod_server import face_down
from fullpod_server.board_text import strip_printed
from fullpod_server.bridge_protocol import (
    DEFENDER_TYPES,
    HELD_PASS,
    PASS_UNTIL_REASON,
    Repeat,
    accepts_answer,
    action_args_for,
    auto_order_label,
    check_engine_alive,
    decision_kind,
    decision_meta,
    declined_mana_loss,
    is_empty_priority_window,
    label_for_choice,
    make_pass_until,
    options_for,
    pay_label,
    remembered_label,
    should_auto_pass,
    summarize_decision,
    unassigned_blocks,
)
from fullpod_server.decisions import DecisionOption
from fullpod_server.seats import CONCEDE, HUMAN_SEAT, HumanSeat

if TYPE_CHECKING:
    from fullpod_server.xmage_game import XMageGame


async def human_loops(game: XMageGame) -> dict:
    """One loop per human seat; the game is over when any of them sees it.
    A seat that is knocked out (dead, or conceded) while others play on
    keeps its loop as a watcher, so the session ends with the game, not
    with the first person out (`watch_out`). On a resume, a replay that
    diverges ends the session too (no game.finished: the game stays
    paused, read-only, with the reason)."""
    tasks = [asyncio.create_task(human_loop(game, h), name=f"seat-{h.seat}") for h in game.human_seats]
    if game.resume_from is not None:
        tasks.append(asyncio.create_task(game.replay_failed.wait(), name="replay-failed"))
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        first = next(iter(done))
        if first.get_name() == "replay-failed":
            return {"resume_failed": game.replay_failure}
        return first.result()
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(BaseException):
                await t


async def relay_chat(game: XMageGame, h: HumanSeat, result: dict) -> None:
    """The engine's messages to this seat — "[System] Couldn't pay for X…"
    when a cast is cancelled for lack of mana — arrive as `recent_chat` on
    the next result. Each is delivered once, to that seat, and is `private`:
    it can name a card in that seat's hand, so `games.redact` drops it for
    every other seat and spectator (#113)."""
    for line in result.get("recent_chat") or []:
        text = str(line)
        if text.startswith("[System] "):
            await game.stream.append(
                "engine.message", {"text": text.removeprefix("[System] "), "private": True}, seat=h.seat
            )


def look_key(pile: dict) -> str:
    """What makes two looked-at piles on consecutive results the same look:
    the pile's name (the engine's window title, which names the source) and
    its cards' engine ids, in order. Names alone would make two copies of a
    card one card; the ids are the engine's own for this game."""
    cards = [c if isinstance(c, dict) else {} for c in (pile.get("cards") or [])]
    return "\x1f".join([str(pile.get("name") or ""), *(str(c.get("id") or c.get("name") or "") for c in cards)])


def look_text(pile: dict) -> str:
    cards = [c if isinstance(c, dict) else {} for c in (pile.get("cards") or [])]
    names = ", ".join(str(c.get("name") or "a card") for c in cards)
    # The pile's name is the engine's window title, "Kinnan, Bonder Prodigy [1]":
    # the source and its zone-change counter (`CardUtil.createObjectRelatedWindowTitle`),
    # which tells two windows apart for XMage's client and tells a person nothing.
    source = re.sub(r" \[\d+\](?= |$)", "", str(pile.get("name") or "")).strip()
    return f"You look at: {names}" + (f" ({source})" if source else "")


async def say_looks(game: XMageGame, h: HumanSeat, result: dict) -> None:
    """What this seat looked at, in its own log, once a look (#93,
    docs/board-ui.md "Revealed and looked-at cards"): the tray shows the
    pile while the engine sends it, the log is where it can be read
    afterwards — a "look at the top five" that finds nothing asks nothing.

    The engine keeps a pile on every result for the seat until the seat's
    next real answer, so the same pile arrives several times and must be
    said once. A pile has no id, so a look is identified by where it is: a
    pile (`look_key`) that was on the seat's previous result is that same
    look still showing; one that was not is a new look. Counted, not a
    set — two identical looks before one window are two piles and two
    lines. And the seat's own accepted answer ends every look it had
    (`XMageGame.answer` empties `looks_said`, as the engine drops the piles
    there), so the same cards looked at again straight after an answer are
    said again even with no pile-less result between.

    The line names cards in a library: `private`, which `games.redact`
    drops for every other seat and spectator and the other people's logs
    leave out."""
    piles = [p for p in (result.get("looked_at") or []) if isinstance(p, dict) and p.get("cards")]
    before = list(h.looks_said)
    h.looks_said = [look_key(p) for p in piles]
    for pile, key in zip(piles, h.looks_said, strict=True):
        if key in before:
            before.remove(key)
            continue
        await game.stream.append("engine.message", {"text": look_text(pile), "private": True}, seat=h.seat)


async def emit_board(game: XMageGame, h: HumanSeat, data: dict) -> None:
    """board.state for a seat: never older than the last one it was sent and
    never the same board twice. Same game_seq is not the same board — the
    engine's seq doesn't tick on every view change — so the gate is content:
    the stream diffs the board against the seat's last one (#76,
    `board_delta`) and appends nothing when the delta is empty, the piles
    are the same and nothing moved (`EventStream.append_board`)."""
    seq = data.get("game_seq")
    if isinstance(seq, int):
        if seq < h.board_seq:
            return
        h.board_seq = seq
    # Printed text the card index supplies stays out of the stream (#78,
    # `board_text`); a copy, so the engine's result the pilots read keeps it.
    data = strip_printed(data, game.card_index)
    # A face-down card its controller can read says so, and by what name
    # (#83, `face_down`); `games.redact` keeps that name from everyone else.
    data = face_down.annotate(data, game.card_index)
    board = data.get("board")
    if isinstance(board, list):
        data = {**data, "board": [_seated(game, p) for p in board]}
    if data.get("combat"):
        data = {**data, "combat": seated_combat(game, data["combat"], board if isinstance(board, list) else [])}
    await game.stream.append_board(data, seat=h.seat)


def _seated(game: XMageGame, player: object) -> object:
    """A board player with its stream seat id (`seat`) beside the engine
    username (`name`, which the stream's rewrite turns into the label): the
    client keys a seat by the id, since a label is a name a person reads and
    nothing makes a name unique (docs/board-ui.md "Seats are ids")."""
    if not isinstance(player, dict):
        return player
    seat = game.seat_of_user.get(str(player.get("name")))
    return {**player, "seat": seat} if seat else player


def seated_combat(game: XMageGame, combat: object, board: list) -> list:
    """The bridge's combat groups with each group's defender as a seat id
    (`defending`), so the client badges an attacker with whom it attacks and
    never matches by display name (docs/api.md `board.state`, #89). The
    bridge names the defender (`CombatGroupView.getDefenderName`): a player's
    engine username, which `seat_of_user` turns into the seat, or a
    planeswalker's or battle's name, which keeps its name as `defender` and
    gets the seat of the player whose battlefield has it. A name neither
    resolves keeps only `defender`."""
    out: list = []
    for g in combat if isinstance(combat, list) else []:
        if not isinstance(g, dict):
            continue
        name = str(g.get("defending") or "")
        group = {k: v for k, v in g.items() if k != "defending"}
        if seat := game.seat_of_user.get(name):
            group["defending"] = seat
        elif name:
            group["defender"] = name
            owner = next(
                (
                    p
                    for p in board
                    if isinstance(p, dict)
                    and any(
                        isinstance(c, dict) and c.get("name") == name and DEFENDER_TYPES & set(c.get("types") or [])
                        for c in p.get("battlefield") or []
                    )
                ),
                None,
            )
            if owner is not None and (seat := game.seat_of_user.get(str(owner.get("name")))):
                group["defending"] = seat
        out.append(group)
    return out


def with_seats(game: XMageGame, options: list[DecisionOption], meta: dict) -> list[DecisionOption]:
    """The options with the seat a player option points at (`ref.seat`, a
    target), and `meta`'s player defenders with the seat each is (`seat`, a
    pod's attack, set in place) — from the engine usernames they carry, the
    same id `emit_board` puts on the board, so the client matches a seat head
    to its option without the label."""
    for d in meta.get("defenders") or []:
        if d.get("kind") == "player" and (seat := game.seat_of_user.get(d.get("name", ""))):
            d["seat"] = seat
    out: list[DecisionOption] = []
    for o in options:
        seat = game.seat_of_user.get(o.ref["player"]) if o.ref and o.ref.get("player") else None
        out.append(dataclasses.replace(o, ref={**o.ref, "seat": seat}) if seat and o.ref else o)
    return out


def board_data(result: dict) -> dict:
    """What a board.state carries from an engine result: the board, its seq,
    the engine's revealed / looked-at piles when it has any
    (docs/board-ui.md "Revealed and looked-at cards") and the current
    combat's groups while there is one (`emit_board` resolves each defender
    to a seat, `seated_combat`)."""
    data: dict = {"board": result.get("board"), "game_seq": result.get("game_seq")}
    for key in ("revealed", "looked_at", "combat"):
        if result.get(key):
            data[key] = result[key]
    return data


async def watch_out(game: XMageGame, h: HumanSeat) -> dict:
    """A seat that is out of a game other humans are still playing: no more
    questions for it, but its board keeps up (`state`, every couple of
    seconds — the engine's own log lines reach everyone anyway) until the
    game ends, and that result is returned like any seat's."""
    while True:
        await asyncio.sleep(2.0)
        result = await game.client.call("state", {"game_id": game.game_dir.name, "seat": h.seat})  # type: ignore[attr-defined]
        await game.note_perf(result)
        check_engine_alive(result)
        await relay_chat(game, h, result)
        if result.get("board"):
            await emit_board(game, h, board_data(result))
        if result.get("game_over"):
            return result


async def seat_out(game: XMageGame, h: HumanSeat) -> dict | None:
    """The engine says this seat has lost while the game is not over. At a
    table where other humans are still in, mark the seat out (`seat.out`,
    so its client can say so) and watch to the end; when it was the last
    person standing the session ends here — an AI-only game plays to
    nobody (the record says who lost)."""
    game.out_seats.add(h.seat)
    if all(s.seat in game.out_seats for s in game.human_seats):
        return None
    await game.stream.append("seat.out", {"label": h.label}, seat=h.seat)
    return await watch_out(game, h)


TAKE_BACK = "__take_back__"
UNDO_ALLOW = "undo:allow"
UNDO_DENY = "undo:deny"


def undo_label(turns: int) -> str:
    return "the start of this turn" if turns == 0 else "the start of last turn"


async def table_allows_undo(game: XMageGame, h: HumanSeat, turns: int) -> bool:
    """Undo at a table with other people asks them first (docs/game-runtime.md
    "Undo"; XMage's rollback-permission dialog). Every other human still in
    the game gets a confirm through the router, beside whatever it was
    asked; the rollback goes ahead when all allow, and the first deny
    cancels it for everyone. A seat that is out is not asked; one whose
    person has dropped is auto-answered after the disconnect grace, and one
    the host skips is answered, with Deny — the question's own default
    (`router.safe_default`): nobody's veto is spent for them. Against AI
    seats alone — the usual game — nobody is asked."""
    others = [s for s in game.human_seats if s.seat != h.seat and s.seat not in game.out_seats]
    if not others:
        return True
    where = undo_label(turns)
    await game.stream.append("undo.requested", {"by": h.label, "turns": turns, "where": where}, seat=h.seat)
    options = [DecisionOption(UNDO_ALLOW, "Allow"), DecisionOption(UNDO_DENY, "Deny")]
    answers = await asyncio.gather(
        *(
            game.router.ask(
                o.seat,
                f"{h.label} wants to undo to {where} — allow it?",
                options,
                meta={"kind": "confirm", "undo_request": True},
                default=UNDO_DENY,
            )
            for o in others
        )
    )
    denied = [o.label for o, a in zip(others, answers, strict=True) if a != UNDO_ALLOW]
    if denied:
        await game.stream.append("undo.denied", {"by": h.label, "denied_by": denied, "where": where}, seat=h.seat)
        await game.stream.append("engine.message", {"text": f"Undo denied by {', '.join(denied)}"})
        return False
    await game.stream.append("undo.allowed", {"by": h.label, "where": where}, seat=h.seat)
    return True


async def say_loop(game: XMageGame, h: HumanSeat, result: dict, args: dict) -> None:
    """Tell a seat it is going in circles (docs/game-runtime.md "Decisions in
    play"). The table's `LoopWatch` counts every human seat's answer the engine
    took — after the auto-passes, after `game.answer` said yes, so a cast the
    engine rejected and the person picked again is a rejection and not a loop;
    every seat's answers, the pilots' included, reset the others through
    `XMageGame.answer`. The fourth repeat of the same normalised action, within
    one turn and with no other seat answering in between, posts `loop.detected`
    for the record and one `engine.message` for the person — the first such
    action of the seat's turn, not each one. The banner itself never blocks,
    never changes an answer and never reaches the opponents (`games.redact`
    drops it from their reads).

    Once the seat has gone round the same way twice (`LoopWatch.offer`), one
    `loop.repeatable` names the round's steps: the banner's "Repeat ×N" is
    offered from it, and `arm_repeat` is what a tap on it reaches. A round
    is read before any one action in it has been taken four times, so the
    offer brings its own banner when the seat's does not already name the
    round (`LoopWatch.banner`) — the client hangs "Repeat ×N" off the banner."""
    hit = game.loop_watch.saw(h.seat, result, args)
    steps = game.loop_watch.offer(h.seat)
    if steps is not None:
        hit = game.loop_watch.banner(h.seat, steps) or hit
    if hit is not None:
        await game.stream.append("loop.detected", {"key_label": hit.label, "repeats": hit.repeats}, seat=h.seat)
        await game.stream.append(
            "engine.message",
            {
                "text": f"Looks like you've gone infinite — {hit.label} {hit.repeats} times with nothing between.",
                "loop": True,  # addressed to one seat: the other logs at a table leave it out
            },
            seat=h.seat,
        )
    if steps is not None:
        await game.stream.append("loop.repeatable", {"steps": [s.label for s in steps]}, seat=h.seat)


REPEAT = "__repeat__:"


def replayed_label(choice: str, result: dict) -> str:
    """The log label of an answer a repeat gave: the one the same answer
    gets when the person gives it (the option's own, or `pay_label`)."""
    if choice.startswith("pay:"):
        return pay_label(choice, result)
    if choice.startswith("auto:"):
        return auto_order_label(choice, result)
    return next((o.label for o in options_for(result) if o.id == choice), choice)


async def arm_repeat(game: XMageGame, h: HumanSeat, result: dict, times: int) -> None:
    """The banner's "Repeat ×N", sent as the answer to the question the seat
    is on (`__repeat__:N`, the marker `pass_until` and `undo` use): arm the
    seat's round for N more goes, or say why there is nothing to repeat —
    no round on record (a resume starts the watch afresh), or this question
    is not the round's next one. The question itself is not answered here:
    the loop asks it again and the repeat gives its first answer."""
    rep = game.loop_watch.repeat(h.seat, times, result)
    if rep is None:
        await game.stream.append(
            "engine.message",
            {"text": "Nothing to repeat here — go round the loop by hand until the banner offers it again"},
            seat=h.seat,
        )
        return
    # A hold would pass the very windows the loop is played in.
    game.pass_until_by_seat.pop(h.seat, None)
    game.repeat_by_seat[h.seat] = rep
    await game.stream.append("engine.message", rep.armed(), seat=h.seat)


async def end_repeat(game: XMageGame, h: HumanSeat, rep: Repeat, why: str = "") -> None:
    """The repeat is over — the count is done, or `why`: say so once. A
    repeat the person already stopped (`Game.stop_repeat`) has said it."""
    if game.repeat_by_seat.get(h.seat) is rep:
        del game.repeat_by_seat[h.seat]
        await game.stream.append("engine.message", rep.ended(why), seat=h.seat)


def defender_names(result: dict) -> dict[str, str]:
    """The attackers window's defenders, id -> name, for the log label of an `atk:p1>P2`."""
    return {
        str(d["id"]): str(d.get("name", d["id"]))
        for d in (result.get("defenders") or [])
        if isinstance(d, dict) and d.get("id")
    }


async def refuse(game: XMageGame, h: HumanSeat) -> dict:
    """An answer the loop cannot read: say so to the seat and ask the same
    question again (the engine still has it pending), rather than raise out
    of the seat's loop — which would end every seat's (`human_loops`)."""
    await game.stream.append(
        "engine.message", {"text": "That answer isn't one this question takes — answer it again"}, seat=h.seat
    )
    return await game.next_decision(h)


async def human_loop(game: XMageGame, h: HumanSeat) -> dict:
    """Drive one human seat until the game ends; returns the final result."""
    result = await game.next_decision(h)
    # The seat said No to "mana … will be lost. Pass anyway?": the next
    # priority window is theirs to spend it in, never passed for them (#53).
    spend_window = False
    if h.seat == HUMAN_SEAT:
        elapsed = asyncio.get_running_loop().time() - game.started
        await game.stream.append(
            "engine.message", {"text": f"Table ready in {elapsed:.0f}s", "setup_seconds": round(elapsed, 1)}
        )
    while True:
        await relay_chat(game, h, result)
        if result.get("game_over"):
            return result
        if result.get("player_dead"):  # this seat is out; the game may go on
            return (await seat_out(game, h)) or result
        if not result.get("action_pending"):
            result = await game.next_decision(h)
            continue
        await say_looks(game, h, result)
        if result.get("board"):
            await emit_board(game, h, board_data(result))
        # A "Pass until…" hold ends the moment its window is here — before
        # the silent pass below can eat that window when it is empty, which
        # left the hold armed through the seat's own main phase (2026-09-19).
        hold = game.pass_until_by_seat.get(h.seat)
        if hold is not None and hold.reached(result):
            game.pass_until_by_seat.pop(h.seat, None)
            hold = None
        if spend_window and decision_kind(result) == "priority":
            spend_window = False
            game.pass_until_by_seat.pop(h.seat, None)
            hold = None
        elif is_empty_priority_window(result) or should_auto_pass(result, h.user, game.stops_for(h.seat)):
            await game.answer(h, HELD_PASS)
            result = await game.next_decision(h)
            continue
        # A "Pass until…" hold: pass the windows the fixed stops would have
        # asked at, each an explicit logged pass (this is what the player
        # asked for, unlike the silent skip above), until the chosen window.
        # Both are `held` to the engine: nobody was asked, so the CPUs' window
        # ceiling keeps counting across them (report a374dd040c).
        # A question that isn't plain priority is asked and the hold survives
        # it (2026-09-19); only the player's own "Stop holding", the chosen
        # window and an attack on the seat (`PassUntil.reached`) end it.
        if hold is not None:
            if hold.covers(result):
                await game.stream.append(
                    "decision.taken", {"choice": "no", "label": f"Pass — {hold.label}"}, seat=h.seat
                )
                passed = await game.answer(h, HELD_PASS)
                if hold.kind == "stack_resolves" and passed.get("success"):
                    # Letting a loop's own triggers resolve is a step of going
                    # round it, as the pass by hand is: without these the
                    # round has a hole where a "Repeat ×N" meets a window it
                    # has no answer for (#99).
                    await say_loop(game, h, result, {"choice": "no"})
                result = await game.next_decision(h)
                continue
            if hold.kind == "stack_resolves" and hold.responded(result):
                # The one hold with a premise a question can end: it was armed
                # against a stack, and a seat responding to that stack — a
                # new spell or activation on it — is a different question.
                # A trigger that asks the person something (a target, a may,
                # an order) is the stack resolving: asked, and the hold goes
                # on through the triggers after it (report 4e5cd87f03).
                game.pass_until_by_seat.pop(h.seat, None)
                hold = None
            # Anything else keeps holding through the question (XMage's own
            # F9, which stays armed through blocks and targets): it is asked
            # as usual — never eaten — and the request says the hold is still
            # on behind it, so the player can stop before answering.
        # A "Repeat ×N" (docs/game-runtime.md "Decisions in play"): the
        # answers of the round the person went by hand, given again — each
        # only to the question it answered then, by the names it picked, as
        # a logged `decision.taken` through `game.answer` like any other. It
        # is over at the count, and at the first thing that is not the loop:
        # a question the round has no answer for (a trigger, an opponent's
        # spell on the stack, "mana will be lost", the engine's own "draw the
        # game?"), an answer the engine rejects, another seat's answer, the
        # next turn, the person's Stop. That question is then asked as usual.
        rep = game.repeat_by_seat.get(h.seat)
        if rep is not None:
            replayed, why = rep.choice(result, game.loop_watch.interruptions(h.seat))
            if replayed is None:
                await end_repeat(game, h, rep, why)
            else:
                label = replayed_label(replayed, result)
                await game.stream.append("decision.taken", {"choice": replayed, "label": label}, seat=h.seat)
                args = action_args_for(replayed)
                # `held`, like a hold's pass: nobody is asked while a repeat
                # runs, so the CPUs' window goes on across the whole run and
                # its ceiling bounds it. Sent plain, every replayed answer
                # ended the window and three CPUs had a fresh cap at each
                # activation of the loop (#97). The engine reads `held` on
                # any answer, not only a pass (`GameHost.answer`).
                answered = await game.answer(h, {**args, "held": True})
                if not answered.get("success"):
                    await end_repeat(game, h, rep, f"the engine rejected {label}: {answered.get('error')}")
                    result = await game.next_decision(h)
                    continue
                rep.done += 1
                await say_loop(game, h, result, args)
                spend_window = declined_mana_loss(result, args)
                if rep.finished:
                    await end_repeat(game, h, rep)
                result = await game.next_decision(h)
                continue
        defenders = defender_names(result)
        options = options_for(result)
        meta = decision_meta(result, holding=hold.label if hold is not None else None)
        options = with_seats(game, options, meta)
        choice = await game.router.ask(
            h.seat,
            summarize_decision(result),
            options,
            meta=meta,
            labeler=lambda c, defenders=defenders, result=result: (
                "Undo (to the start of this turn)"
                if c == "__undo__:0"
                else "Undo (to the start of last turn)"
                if c.startswith("__undo__")
                else "Concede"
                if c == CONCEDE
                else "Take back the mana tapped"
                if c == TAKE_BACK
                else f"Repeat the loop ×{c.removeprefix(REPEAT)}"
                if c.startswith(REPEAT)
                else f"Pass — {PASS_UNTIL_REASON.get(c.removeprefix('__pass_until__:'), 'holding')}"
                if c.startswith("__pass_until__:")
                else remembered_label(c, result)
                if c.startswith("always:")
                else auto_order_label(c, result)
                if c.startswith("auto:")
                else pay_label(c, result)
                if c.startswith("pay:")
                else label_for_choice(c, defenders)
            ),
            accepts=lambda c, result=result: accepts_answer(c, result),
        )
        if choice == CONCEDE:
            # The engine already has the concession (`Game.concede`); this
            # question is moot. Ask again: the next result says how it ended.
            result = await game.next_decision(h)
            continue
        if choice == TAKE_BACK:
            # XMage's UNDO: untap what this seat tapped at this window
            # (docs/game-runtime.md "Undo"). The engine renders the same
            # window again over the restored state; next_decision hands it out.
            tb = await game.client.call("take_back", {"game_id": game.game_dir.name, "seat": h.seat})  # type: ignore[attr-defined]
            game.loop_watch.forget(h.seat)
            if not tb.get("success"):
                await game.stream.append(
                    "engine.message",
                    {"text": f"Nothing to take back: {tb.get('error') or 'the engine declined'}"},
                    seat=h.seat,
                )
            result = await game.next_decision(h)
            continue
        if choice.startswith("__pass_until__:"):
            # The menu choice is itself a pass at this window; the hold covers
            # the ones after it. An unknown kind is just the pass.
            kind = choice.removeprefix("__pass_until__:")
            hold = make_pass_until(kind, result, h.user, game.prev_seat_user(h.seat, result))
            if hold is not None:
                game.pass_until_by_seat[h.seat] = hold
            passed = await game.answer(h, {"choice": "no"})
            if kind == "stack_resolves" and passed.get("success"):
                # A hold over the stack the seat's own loop made is part of
                # going round, where a hold over other seats' turns is the
                # end of the run: the pass that arms it, and each one it
                # gives (above), is a step like the pass by hand (#99, report
                # ffeb05e591: armed every iteration, so no round was ever
                # whole).
                await say_loop(game, h, result, {"choice": "no"})
            else:
                game.loop_watch.forget(h.seat)
            result = await game.next_decision(h)
            continue
        if choice.startswith(REPEAT):
            times = re.fullmatch(r"[0-9]{1,3}", choice.removeprefix(REPEAT))
            await arm_repeat(game, h, result, int(times[0]) if times else 1)
            result = await game.next_decision(h)
            continue
        if choice.startswith("__undo__:"):
            undo = re.fullmatch(r"__undo__:([0-3]?)", choice)
            if undo is None:
                result = await refuse(game, h)
                continue
            turns = int(undo[1] or 0)
            if not await table_allows_undo(game, h, turns):
                # Denied: the question this seat was on is asked again.
                result = await game.next_decision(h)
                continue
            rb = await game.client.call("rollback", {"game_id": game.game_dir.name, "seat": h.seat, "turns": turns})  # type: ignore[attr-defined]
            if rb.get("success"):
                # What the seat did since the point it rewound to never
                # happened: a replay of it is not a repeat (#138).
                game.loop_watch.rewound(h.seat)
            else:
                game.loop_watch.forget(h.seat)
                await game.stream.append(
                    "engine.message",
                    {"text": f"Undo not possible: {rb.get('error') or 'the engine declined'}"},
                    seat=h.seat,
                )
            result = await game.next_decision(h)
            continue
        try:
            args = action_args_for(choice)
        except ValueError:
            # `DecisionRouter.offers` keeps a malformed answer from a browser
            # out; this is the loop's own guard, so one bad answer is asked
            # again and never ends the seat's loop — and with it the table's.
            result = await refuse(game, h)
            continue
        answered = await game.answer(h, args)
        if not answered.get("success"):
            note = f"Engine rejected that: {answered.get('error')}"
            if answered.get("retryable", True):
                # The question is still pending; next_decision returns it again.
                await game.stream.append("engine.message", {"text": note}, seat=h.seat)
            else:
                await game.stream.append("error", {"message": note}, seat=h.seat)
            result = await game.next_decision(h)
            continue
        await say_loop(game, h, result, args)
        spend_window = declined_mana_loss(result, args)
        result = await game.next_decision(h)
        if choice.startswith("blk:"):
            lost = unassigned_blocks(choice, result)
            if lost:
                names = {
                    c.get("id"): c.get("name")
                    for p in (result.get("board") or [])
                    for c in (p.get("battlefield") or [])
                }
                for b_id, a_id in lost:
                    await game.stream.append(
                        "engine.message",
                        {
                            "text": f"{names.get(b_id, b_id)} can't block {names.get(a_id, a_id)} — the engine left it unassigned"
                        },
                        seat=h.seat,
                    )
