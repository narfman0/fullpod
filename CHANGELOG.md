# Changelog

What changed for players, one promotion at a time.

## 2026-09-18 — 6dc2d2a

Token art and card rules text render properly, the game you are in is a link you can reload or share, and card art and printings come from bundled data instead of live lookups.

**Fixes**
- Token creature art now displays correctly instead of showing as text
- Card rules text now displays formatting correctly, including italics and special characters

**Changes**
- Your current game is now in the URL, so you can bookmark or reload to get back to your board
- New Copy link button in the board header shares an account-free live link with friends
- Leaving or pausing a game takes you to History where you can Rejoin or Resume
- Card art and printings load instantly from bundled data instead of live lookups, and work even when Scryfall is down

## 2026-09-18 — 4cfa172

Watch games live and dive deeper into your plays with new spectating and review tools. Also fixed: "Pass until my turn" no longer stops at the first opponent spell, and share links to running games no longer reveal hidden hands.

**Fixes**
- Pass until my turn now continues through opponents' spells and won't interrupt unless you need to make a real decision (choosing a target, paying mana, assigning blocks, or answering a question)
- Fixed a privacy issue where share links to active games could expose other players' hands — spectators now see hidden hands the same way as the live game does

**Changes**
- New Spectate tab in the lobby: watch any public game as it happens or replay one that finished recently
- When spectating a live game, you can scrub backward through what's happened and press Live to jump back to the current turn; when the game ends, it seamlessly becomes a replayable record
- After your game finishes, request an AI-powered after-action report: get a summary of your play, the turns where your decisions mattered most (jump to any of them in the replay), your patterns, and notes on your deck
- Your game reviews are saved to your account under Your reviews — they stick around even if you delete the game from History
- Account page now scrolls properly on phones

## 2026-09-18 — 96a4a910

Tutors only offer legal picks now, Pass can be held to skip ahead to a chosen window, and every seat gets its own playmat.

**Fixes**
- Tutors and other library searches now offer only the cards you can legally pick (a creature-only search no longer lists your lands)
- Auto-order and Pass all buttons now disappear while running instead of staying on screen as disabled

**Changes**
- Hold the Pass button to set it to pass until your turn, the previous seat's end step, or the stack resolves
- Pass is now a split button: tap the dropdown to open the pass-until menu
- Auto-order button answers a run of your own trigger-order prompts with the engine's default order in one tap
- Pass all button clears a multi-item stack in one tap, stopping when something new is added
- Pick a felt per seat and per commander on your account page for custom playmats, optionally featuring your commander's art (opponents won't see it if you keep it private)
- Pile count indicators on stacked permanents are now larger, ringed, and stay upright when tapped
- New tables default to one free mulligan instead of strict London rules
- You can now disable the "your report is closed" email from your Account settings

## 2026-09-18 — 9c6f4f43

Fixed stretched card art on hover and a mana-payment bug, tidied up the battlefield with stacked piles, gave tokens real card art, and added this changelog so you will see what changed after every update.

**Fixes**
- Card hover preview no longer stretches out of proportion
- Floating mana is offered again instead of being silently spent by AutoPay

**Changes**
- Battlefield: matching permanents (tokens, basic lands) now stack into one counted pile
- Tokens now show their real card art, with your own and each deck's override picks
- A small "what's new" notice appears in the lobby after each update
