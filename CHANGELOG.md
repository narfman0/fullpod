# Changelog

What changed for players, one promotion at a time.

## 2026-12-31 — 6d07c165

This update fixes several AI and game state issues that were causing problems during gameplay.

**Fixes**
- Undoing and replaying the same land multiple times no longer incorrectly triggers the infinite loop detection
- Computer opponents no longer overdraw their entire library, preventing unexpected losses
- Computer opponents now correctly prioritize responses in tight situations, like activating Homeward Path to recover a stolen creature before it's destroyed

## 2026-12-30 — 8452c4d2

This update adds a new precon and upgrades to a newer version of the game engine, bringing more cards into play.

**Changes**
- 62 more cards are now playable thanks to an upgrade to XMage 1.4.64
- New precon available: Tricky Terrain, led by Omo, Queen of Vesuva (now 165 total precons)

## 2026-12-22 — 491f677d

This update focuses on security, game fairness, and information privacy—sign-in is now safer, hidden information stays hidden, and game state handling is more robust.

**Changes**
- Sign-in links from email now open a confirmation page instead of signing you in directly
- New accounts start without a display name—set one under Play → Your name to be findable in searches
- Host Skip now requires waiting five minutes after a decision starts before it can be used
- Undo votes now count disconnected or skipped players as voting no
- Hidden information stays hidden: opponents won't see which card you picked from your library or hand, or a computer opponent's picks, until the game ends
- Paused games now hide other players' hands like running games do
- Invalid answers no longer end the table—the game simply asks the question again
- Hosts can maintain up to three open tables and invite players they follow or have played with previously

## 2026-12-19 — 15de7577

Card art and token art now persist correctly when you rejoin a game or reload the page during play.

**Changes**
- Rejoining a game or reloading the page now displays card images properly instead of showing plain name tiles until a second reload
- Your chosen card art, token art, and rest-of-deck list are preserved when you resume a game from History

## 2026-12-11 — 53fb9726520e

Improved support for spells with multiple cost types. Delve now works flexibly with mana payments, and the AI makes smarter decisions about responding to threats.

**Fixes**
- Delve spells now let you delve first then pay mana with lands, instead of lands disappearing when you try to delve after spending mana
- AI opponent no longer wastes its hand discarding to Nezahal, Primal Tide when it won't help

**Changes**
- After convoke or improvise, you can still use lands and other tap-only sources to pay the rest of the cost—only sources with extra costs like sacrifices are restricted, and the prompt now tells you which is which
- AI opponent now evaluates plays based on what happens after the stack fully resolves, so it won't burn resources responding to spells it can't actually stop

## 2026-12-10 — 438b9418

We've cleaned up the account sheet and deck builder to show only the information relevant to you.

**Changes**
- Account sheet and deck builder now display only relevant information for your account

## 2026-12-10 — a35cc471

Full Pod is now open to everyone—sign up with your email directly.

**Changes**
- Anyone can now sign up with their email on the sign-in screen without needing an invite

## 2026-12-08 — e7f62886098c

The computer opponent now plays life payment spells more carefully, treating its life total as a resource to preserve instead of spending recklessly.

**Fixes**
- Fixed AI spending almost all its life on Toxic Deluge — it now pays only what's needed to remove threats, capped at half its life total

**Changes**
- AI opponent now caps all 'pay X life' effects at half its life total

## 2026-12-04 — 1ad47969cf1c

This update fixes several game logic issues and improves the CPU's decision-making in complex combat and ability scenarios.

**Fixes**
- Fixed blocking with creatures that also have tap abilities—you can now properly assign them as blockers without issues
- Dungeons now clearly show which room you're in and display what each room does instead of showing bare room names
- Face-down exiled cards you can cast now show their name and highlight when they're castable
- CPU no longer uselessly discards its hand or pays life for abilities that don't benefit it
- CPU is smarter about passing in crowded board states instead of repeatedly wasting resources on ineffective actions

## 2026-11-28 — 4c58ca5b

We've improved infinite loop detection to be more reliable and less spammy. The app now recognizes repeating loops much faster and won't interfere with certain actions you take within them.

**Fixes**
- "Repeat ×N" is now offered the second time you repeat a loop in the same order, instead of waiting for four identical actions
- Loops that use Auto-order on triggers can now be repeated
- Passing a loop's own triggers with "Pass until the stack resolves" no longer prevents repetition
- Reduced repetitive "infinite loop" banners to one per loop instead of one for each card involved

## 2026-11-27 — bce6ccd1

This update speeds up long repeated actions against AI opponents and adds four new precons to play with, plus some quality-of-life improvements to targeting and deck gameplans.

**Fixes**
- Repeat ×N on a loop no longer pauses for CPU opponents to think at each iteration — their thinking time is capped across the whole repeat, so long repeats run much faster

**Changes**
- Four more precons now available: Blame Game, Revenant Recon, Multiverse Reforged, and Wakanda Forever (164 total)
- Pressing Done on "up to N" choices (like targeting, delve, or convoke) now only asks for confirmation once instead of twice
- Gameplans for your own decks now use complete card text, both sides of two-faced cards, power/toughness, loyalty, and your commander's name — generate a new one to update an existing plan

## 2026-11-26 — f1652811

This update brings 335 new cards to Full Pod, including Star Trek and Star Trek Commander sets plus many classic commander staples, along with fixes for hundreds of card abilities.

**Changes**
- 335 new cards now playable: Star Trek, Star Trek Commander, Jace Multiverse Architect, and other long-missing staples
- Hundreds of upstream rules fixes for cards and abilities
- Convoke is now easier to use — pick multiple creatures at once instead of clicking one at a time, and you can tap lands first as before

## 2026-11-25 — a9427116

This update fixes several tricky edge cases with mana production and infinite loops, and gives you better feedback when the game can't do what you're asking.

**Fixes**
- Kinnan and similar cards now count their mana bonus when deciding what spells you can cast, so your turn won't pass if you actually have the mana
- Better error messages when the game can't use a target (like a card in a graveyard under Ground Seal) — it now explains why
- Looking at cards with nothing to choose now displays them in a tray so you can see what you looked at, and your log records it

**Changes**
- Infinite loops now offer a Repeat xN option (up to 100x): once you've looped twice, you can fast-forward through multiple copies of your answers

## 2026-11-03 — a1193f0d

Combat clarity improvements make it easier to follow multi-player attacks and see exactly what's happening at each combat step.

**Fixes**
- The action bar now shows the specific combat step you're in (declare attackers, declare blockers, combat damage, or end of combat) instead of just saying "Combat"
- When the CPU attacks multiple players, each attacking creature displays a badge showing which seat it's attacking and remains visible throughout combat—hover the badge to highlight the defending player
- Fixed a critical bug where the CPU would counter its own spells; storm copies now correctly keep their original target instead of retargeting onto the CPU's own spells

**Changes**
- Attackers now nudge toward the seat they're attacking when attacks are declared, making the target clearer at a glance

## 2026-10-21 — 59c8eef5

CPU opponents are now smarter about creature types and tribal synergies. They'll pick the right tribe when playing cards that let them choose one, and they handle legendary creatures more sensibly under the legend rule.

**Fixes**
- CPU opponents no longer lose legendary creatures to the legend rule when they have a token copy in play
- CPU opponents now choose their own creature type instead of a random one when playing cards like Titan of Littjara

**Changes**
- CPU opponents pick creature types strategically across ~45 cards including Icon of Ancestry, Cavern of Souls, Kindred Discovery, and Engineered Plague

## 2026-10-15 — b08109e9

We've streamlined spell payment and fixed premature "empty" messages throughout the app. The payment interface now suggests a smart default and handles your whole mana pool at once, while loading states are now shown honestly across decks, history, and other lists.

**Changes**
- Spell payment now suggests an optimal mana selection by default, prioritizing floating mana and cleanest sources — tap lands to adjust or tap mana chips to keep/spend colors, then hit Pay to pay everything at once
- Lists throughout the app now show 'Loading…' while fetching data instead of incorrectly showing 'No decks yet', 'No games yet', or empty states before the server responds

## 2026-10-15 — 30dcaee0

The deck editor got a major UX overhaul with better phone support, clearer card feedback, and smarter layout so your whole deck fits on one screen.

**Changes**
- Unsaved changes are now tracked — a dot shows on Save, and you'll be warned before losing edits if you navigate away
- On desktop, hover over a card tile to see it large enough to read; on phone, the toolbar menu folds into a compact ⋯ icon
- The editor opens to a summary row showing your commander, colors, card count, bracket, mana curve, and any warnings at a glance
- Search results now tell you when a card is already in your deck, and cards outside your commander's colors are dimmed
- Warnings are now a clickable button showing all issues, including an 'off-color' badge on problem cards
- Undo card removal — removed cards show a 'Removed X · Undo' toast for six seconds and restore with their printing and tags
- The list view is optimized for singleton: cards sorted by mana value (with a name toggle), steppers only where you need them, and multi-column layout on wide screens so your whole deck fits at once

## 2026-10-14 — 347538b9

Better commander handling in the deck builder and deck import. We've made it easier to set and swap commanders, and it now works the way Moxfield does when you paste a decklist.

**Changes**
- Pasting a decklist with the commander as its last line now automatically marks that card as the commander — no blank line needed
- Setting a card as commander now moves it out of the main deck so your deck stays at exactly 100 cards
- Swapping commanders puts your old commander back into the main deck instead of removing it
- "Remove as commander" returns that card to your main deck rather than dropping it entirely

## 2026-10-14 — 07740505

Android improvements make it easier to read cards without accidentally triggering text selection or sharing options.

**Changes**
- On Android, holding a card to read it no longer selects text or pops up the copy/share menu

## 2026-10-09 — 419c4d90

Better use of space on mobile phones so you can see more cards at once.

**Changes**
- On mobile phones, your commander, graveyard, and exile zones now stack above your battlefield instead of beside it, giving your battlefield full width and letting you see more cards in each row

## 2026-10-06 — 0fbc6c7f

Infrastructure improvements for better reliability and data safety.

**Changes**
- All your account data and game records are now stored in the cloud, ensuring nothing is lost during server maintenance or updates

## 2026-10-06 — 4580afa6

You can now see the full text of your foretold cards without giving away secrets to other players.

**Fixes**
- Clicking a foretold or face-down card you control now shows you its printed text, while other players and spectators continue to see only that it's foretold or face down

## 2026-10-06 — b14cf97f

We've fixed a performance issue that was causing the app to repeatedly query the server for token information during gameplay.

**Fixes**
- Fixed excessive server requests for token card data (Treasures and other tokens) that were causing performance issues during games

## 2026-10-06 — 4583d557

Games are now safer from unexpected interruptions. Your progress is saved to the server at the start of each turn, so you'll only lose at most the current turn if something goes wrong.

**Changes**
- Games automatically save at the start of each turn, protecting your progress from server crashes or restarts
- Paused games can now resume even after server maintenance or disk replacement

## 2026-10-06 — e5bbaf34

Game replays are now preserved independently, and the server correctly updates its card database when the engine changes.

**Changes**
- Finished games are backed up off the server, so replays and share links of old games keep working even if the server's disk is replaced
- The server now uses the card database that matches its current engine, instead of keeping the one from its initial startup

## 2026-10-06 — 0c0e9e06

A major performance overhaul makes replays nearly instant and keeps big token boards smooth, while fixing spectator privacy and improving how you see card details.

**Fixes**
- Spectators can no longer see cards you're looking at when you scry or peek at the top of your library

**Changes**
- Replays now load instantly by rebuilding the board from a small download instead of fetching every position
- Live games send only board changes after each decision, keeping token-heavy games fast
- Game records are dramatically smaller — a 92 MB four-player game now takes about 2.5 MB
- Opponent abilities (like Swiftfoot Boots or Urborg effects) now display as badges, matching how yours appear
- Card detail sheets show printed text from the database, even for cards in graveyards and other hidden piles

## 2026-10-06 — 0982a3e8

We've improved performance and messaging across the app, plus fixed a data cleanup issue.

**Fixes**
- Deleting a game's history now works correctly even if there's a closed problem report attached

**Changes**
- Gameplan generation, deck strengthening, and game reviews are now limited to 10 per hour—you'll see a clear message instead of an error code when you reach the limit
- Game history, spectating, and player pages now load faster by using a smarter index instead of scanning all games

## 2026-10-05 — 77221580

We've added 17 more Commander precons to the app—including March of the Machine, Foundations, Secrets of Strixhaven, Turtle Power!, and the Hatsune Miku Secret Lair deck. You can now play with or against 160 precons in total.

**Changes**
- 17 more Commander precons now available: March of the Machine (5), Foundations (5), Secrets of Strixhaven (5), Turtle Power!, and Hatsune Miku Secret Lair
- Total precon collection now includes 160 decks for you to play with or against
- All new precons include AI gameplans for computer-controlled pilots

## 2026-10-05 — afa80656

The game engine has been updated with support for about 375 additional cards from recent sets including Foundations Commander and Reality Fracture, plus a quality-of-life improvement to how Ichor Elixir works.

**Changes**
- About 375 new cards added, including many from Foundations Commander, Reality Fracture, and other recent Commander sets
- Ichor Elixir now lets you choose which planar die result to keep instead of which one to ignore

## 2026-10-04 — 00eaa2f2

AI pilots on preconstructed decks now play with auto-generated gameplans that are reviewed for accuracy, making their plays more reliable and consistent with each card's actual rules text.

**Changes**
- AI pilots use pre-generated gameplans that are reviewed card-by-card, reducing misplays from misread abilities
- Your first game against a precon deck starts instantly without waiting for gameplan generation

## 2026-10-04 — 302f0c7a

This update streamlines how you set up games and manage your account, with clearer plans and easier invites, plus some stability improvements.

**Changes**
- Account sheet now clearly shows your plan (free, supporter, or pro) — all let you play unlimited games, plans differ only in monthly LLM credits
- Invite people directly from the table: you can now invite anyone you follow or have played with in one click
- The Play tab shows open games you can join: ones you were invited to, or tables hosted by people who follow you or have played with you
- Picking your own deck no longer changes which precons your opponents face
- Server is now clearer about capacity — the lobby tells you when it's full, and rejected games show a message instead of slowing things down
- Simultaneous games after server updates no longer crash — they'll both start properly

## 2026-10-02 — 5ff6a32e

We've fixed several mana payment issues that were creating frustrating loops and false warnings when spending mana during a game.

**Fixes**
- Paying mana with multiple lands selected no longer requires confirming the payment for each one individually
- Restricted mana (like Mox Jasper's red or Unclaimed Territory's green) now only appears as a pool option when it can actually be spent
- Mana from Savage Ventmaw and Sakura-Tribe Springcaller now correctly stays in your pool through the end of turn without repeated warnings
- Declining to pass when mana will be lost now opens the spend window instead of asking the same question again

**Changes**
- Paused games now display the correct turn number when resuming

## 2026-10-01 — 8082a51a

Gameplay improvements across resuming, targeting, and the game-end flow. Your games are now saved continuously and survive engine updates, and we've streamlined several interactions to be faster and less fiddly.

**Changes**
- Every game is saved as you play, so a paused or interrupted game comes back in a second, exactly where it was
- Games survive an engine update without ending — the server replays them to verify they still work
- When a game ends, a popup offers Play again, View board, Replay, Review, and Lobby options
- Play again keeps the precon you picked by name instead of dealing a new random one
- A solo game you walk away from is parked after 10 minutes instead of an hour
- A zone sheet stays open while you pick several cards from it, so multi-card effects like Delve stay streamlined
- A target you picked while dividing damage can be taken back
- Hovering over an opponent's name no longer swaps the table for their board — use arrow keys or press-and-hold to peek instead

## 2026-10-01 — 86e9bdf3

Better multiplayer stability and smarter AI opponents. We've fixed several issues that could stall or crash games, and added more reviewed decks for you to play against.

**Fixes**
- Massive land returns no longer crash your game — the board updates smoothly and play continues
- AI opponents no longer loop pointless abilities that would stall the table indefinitely
- AI opponents no longer cast helpful Auras on your permanents instead of their own

**Changes**
- Nine reviewed decks added to the new-game wizard, with three at each of brackets 2, 3, and 4

## 2026-09-29 — e1e65899

Multi-source payment now works smoothly, and games resume with their exile zones intact. Plus improvements to AI timing controls and better clarity on pass behavior.

**Fixes**
- Multi-source payment now works in one click — select multiple lands or Treasures, press Pay, and all are tapped at once
- Games resumed after an engine restart now keep their exile zone intact, so casting from exile and cascade effects work properly

**Changes**
- Pass holds now show what each one waits for and when they stop (when someone responds, you're attacked, or your turn comes) — no more guessing
- Set CPU opponent thinking speed (Quick, Normal, or Patient) in the game wizard or table settings, and the host can adjust it mid-game
- The AI now names sensible numbers on ten more 'choose a number' cards instead of random ones
- Saved game boards are smaller and update less frequently, so long multiplayer games stay smooth
- Seats with the same label are now properly distinguished everywhere on the board — targeting, blocks, and commander damage all respect individual seats
- Linked Moxfield decks keep their hyperlink and sync properly from the owner's machine

## 2026-09-28 — 763675e2

Fixed a rare issue where the table could get stuck waiting after cancelling an ability or undoing a turn.

**Fixes**
- The table no longer hangs if you cancel an ability activation or undo a turn while the server is busy

## 2026-09-28 — f581fe7d

Stack resolution is much faster and smoother, with better support for huge trigger chains and clearer information on your board.

**Fixes**
- "Pass all" and "Pass until the stack resolves" now pass through the triggers that resolving the stack adds, and stop only when someone responds
- A run of identical triggers resolves instantly instead of making the AI think separately for each one—29 Scute Swarms now resolve in seconds instead of minutes
- Auto-order now handles your entire trigger run at once instead of prompting for each trigger individually
- Library cards (Oracle of Mul Daya, Courser of Kruphix) now display the revealed top card on your seat and let you tap to read it
- At declare blockers, the bar now shows a concise summary (like "61 creatures can't block Vilis (flying)") and stays capped so your battlefield stays visible

**Changes**
- Mirror (your deck against itself) is now a choice on the new-game wizard's Opponents step, beside "Your decks…", rather than a button on the deck card
- "Auto-order" and "Pass all" no longer reset between prompts, so they stay active until the step ends

## 2026-09-26 — 946ae64b

Creatures now clearly display their printed power and toughness when it differs from their current stats, making it easier to understand why abilities trigger or don't trigger.

**Fixes**
- Creatures now visually show their current power and toughness in color (green for boosted, red for reduced), with printed values displayed for reference
- A boosted creature's myriad copies no longer look wrong: the original shows its boosted size in colour while the copies enter at the printed size, which is why a "power 5 or greater" trigger doesn't see them

**Changes**
- The card sheet displays printed power and toughness alongside current stats whenever they differ
- Power and toughness on the board are underlined in green when boosted above printed values and red when reduced, for both your creatures and opponents'

## 2026-09-26 — 740d9960

Full Pod now lets you play against your own decks, with AI pilots following written strategies. Set up a gameplan for any deck and watch AI opponents pilot them intelligently in games.

**Changes**
- Play against your own decks: pick them as opponents in the New game wizard or assign them to AI seats at a table
- Create and save a Gameplan for every deck—write your strategic intent or generate one from the deck's cards
- Mirror mode: play one of your decks against itself with two different AI pilots following the same gameplan
- AI reads your gameplan to understand deck intent, making "Make this deck stronger" suggestions smarter
- Duplicate a deck to make variants easily—copies include its gameplan so you can tweak and play immediately
- Gameplans travel with curated decks you clone, preserving the reviewed strategy from the curator

## 2026-09-24 — a4bf1c83

We've fixed several critical issues with the engine crashing and damage division, and made opponent mana easier to read at a glance.

**Fixes**
- Engine crashes no longer end your game—they're now paused and can be resumed from the lobby, with the crash reason displayed
- Splitting damage among targets: pick one creature and press Done and it takes all of it. The prompt now says what each target takes and what Done does (a creature can only be picked once, which is why it leaves the list)
- Opponent mana displays as a clearer count instead of pips, and shows as solid when they have mana available to respond to you

**Changes**
- The engine now limits CPU opponent calculations on divide-damage triggers to prevent memory issues
- If the engine does run out of memory, all games are paused and saved instead of lost, so you can resume them
- Floating mana pools now display as a number when you have more than three of a single colour, with a multiplier to keep the display compact — hover the mana pool to see the full breakdown

## 2026-09-23 — 413b81e6

This update fixes board focus duplication and mana doubler counting, and improves combat clarity with smarter blocking and attack tax handling.

**Fixes**
- Focusing one opponent's board no longer leaves a duplicate copy on the table
- Mana doublers now properly count toward your mana pool, so the payment bar and "Pay" button reflect what you can actually spend

**Changes**
- Blocking now only offers legal block assignments, with unavailable blockers dimmed to show why
- "Attack with everything" now properly pays attack taxes like Propaganda and Ghostly Prison, asking for each tax instead of failing silently

## 2026-09-23 — 611e6609

We fixed an issue where attack taxes weren't giving you the option to pay with your available mana sources, leaving you with only the choice to cancel your attack.

**Fixes**
- Paying Propaganda, Ghostly Prison, and similar attack taxes now properly shows your available lands and mana sources so you can pay and attack

**Changes**
- Mana sources in hand, such as Simian Spirit Guide, are now offered when you need to pay a cost

## 2026-09-23 — bce6c978

CPU opponents are now smarter and faster, and you'll see what they're doing while they think.

**Fixes**
- Games no longer stall between CPU actions—they think for 3 seconds max, all together within 8 seconds
- CPU opponents make better decisions on cards like Wheel of Misfortune, choosing numbers that keep their hand or draw as intended
- CPU opponents now split piles evenly on cards like Fact or Fiction instead of putting every card in one pile
- "Pass until my turn" now stops when you're attacked so you can respond before blocks are declared

**Changes**
- The waiting bar now shows which CPU is thinking and for how long, or tells you when the game is being saved
- CPU opponents make safer choices on other number-picking effects, staying well below their own life total

## 2026-09-20 — 1b0eb2f8

The Decks tab has been redesigned to make building, importing, and playing easier. We've improved organization, clearer labeling, and better accessibility throughout.

**Changes**
- Decks tab now opens showing your decks, with New deck, Import, and Sync in the heading and Play as the primary action
- Import now accepts one card per line with commander last after a blank line, or a Moxfield link that stays linked
- Leave the deck name blank on import and it's named after its commander automatically
- Import opens the editor immediately and shows what came in (e.g. "Imported · 100 cards") — duplicate imports are prevented
- "Curated decks" and "Preconstructed decks" are now clearly labeled with deck strategies visible, and can be opened from keyboard and read as buttons
- Colour pips now show their letter so deck colours are readable without relying on colour alone
- Bracket mentions explain what a bracket is on hover, and group headings show "Bracket 3 · Upgraded — 4 decks"
- The one-tap × that deleted a curated deck for everyone is gone — curated decks change only by commit

## 2026-09-20 — c688d096

Free practice games now persist through server updates and can be paused and resumed — with an AI pilot taking the computer's seat if you like.

**Changes**
- Free practice games now survive server restarts and updates—your board is saved at every decision point
- Paused practice games can be resumed with an AI pilot in the computer's seat, giving you more control over how you play
- Card details and hover peeks now show the same art printing that appears on the board

## 2026-09-20 — 6a9732d2

History now lets you search and filter through all your games, with shareable filtered views and a cleaner interface across the app.

**Changes**
- History pages through all your games (no 100-game limit) with search by deck, player, format, or game ID, and filters for result, format, date range, and who you played with
- Filtered History views are shareable links — search and filters live in the address, and Back undoes a filter
- Row actions in History, People, and Spectate are now glyphs (share, hide, report) to fit on phone screens; hover to see labels, and main actions stay as words
- Consistent glyphs across the app — Account, Settings, Send an idea, Sign out, and Report work the same in the lobby and game header
- Replay games have their own Share button in the header, so you can pass along a public game from inside its replay
- Removed the prompt-cache hit rate from the usage pill and Health page — it wasn't a useful metric at current model sizes

## 2026-09-20 — f1142cd

This release brings a redesigned deck editor, a new Considering board for cards you're thinking about, and better ways to organize and keep track of your cards.

**Changes**
- The server now stays awake while any game is running, preventing interruptions from your phone screen going dark or a tab going to the background
- Deck editor is now a single panel with a compact search box at the top — hits pop up below and cards are added with Enter or a click
- New Considering board holds cards you're thinking about outside your deck, with no impact on the 100-card limit or deck validation
- Add personal tags like 'ramp' or 'wincon' to cards, view them as chips, and filter your deck list by tag
- Decks tab is streamlined: each row shows Play, Edit, and Sync; Strengthen and Delete moved to the deck editor itself
- In search results, star a legendary creature to set it as your commander
- Edit as text preserves your tags and includes a Considering section, so pasting a list back in keeps everything intact
- Syncing from Moxfield now imports their maybeboard into your Considering board

## 2026-09-19 — 9a703d68

A major update to the deck hub, game UI, and AI features. Pick from precons and curated AI decks, get AI suggestions to strengthen your deck, sync with Moxfield, and enjoy many quality-of-life improvements during play.

**Changes**
- Unified Decks tab: browse all your decks, precons, and AI opponents' decks in one place—open any read-only, then Clone or Play
- Strengthen your deck with AI suggestions that propose specific card swaps with reasoning, applied one at a time in the deckbuilder
- Link a deck to its Moxfield page and Sync it from the lobby to see which cards came in and went out
- LLM features now use a credit balance shown in the lobby; each action displays its cost before running
- Chat with other players at the table (on by default); the host can disable it in table rules, and spectators can read but not write
- Hold Shift + a digit to peek at another player's board
- Better hand management: large hands fan to fit the dock, cards under your pointer lift clear, and identical cards stack as one pile
- Cards you can't play now explain why: sorcery speed, tapped, unpayable cost, or missing mana
- Four new precons added: Family Matters, Death Toll, Miracle Worker, and Dance of the Elements

## 2026-09-19 — 9b694287

Tester accounts: the host can keep AI features open for a few people while they are switched off for everyone else.

**Changes**
- Hosts can now mark accounts as testers from the Admin page (People table, role cell)
- Testers retain access to LLM opponents, deck generation, and game reviews when AI features switch to owner-only for other players
- Plan and budget limits still apply to all accounts

## 2026-09-19 — eee68f7d

Multiple quality-of-life improvements to multiplayer attack choices and timing controls, plus a new undo button for untapping mana during payment.

**Fixes**
- Attacking at a pod (two or more opponents) is now much faster: pick all your defenders in a single window instead of three prompts per creature
- The seat ring around the board and turn order menu now reflect the actual turn order, not alphabetical
- "Pass until X's end step" no longer accidentally skips into your own main phase when an end step is empty
- Cards playable from your graveyard or exile (flashback, an adventure's creature after Stomp) now light up in their zone and cast with their real cost, instead of a bare "activate" button

**Changes**
- New "↶ Take back" button lets you undo mana taps at the current priority window and get the same prompt again
- Smart stops now pause at strategic moments: before combat if you have instant-speed interaction, and after declaring blocks so you can cast tricks
- Full control (F) now stops at every window including upkeep, draw, and end of combat, so timing-sensitive plays like Sensei's Divining Top before your draw are always reachable
- Game log now tracks which seats were attacked and who took back mana

## 2026-09-18 — a74243cb

A sweep of what the engine knows and the board didn't show: casting no longer stops on your own spell, convoke and delve can be paid, multi-target prompts show what you picked, and the board carries hints, damage, the monarch, emblems, revealed cards and more.

**Changes**
- Casting a spell no longer asks you to respond to your own spell — the game moves on, as Arena and XMage do; toggle Full control (F) to hold priority and respond to your own spells
- Convoke, delve, improvise, and assist can now be paid through the mana prompt — just tap lands first, then hit the button for the alternate cost
- When picking multiple targets, your selections stay highlighted and the button changes to 'Done' once you've picked at least one
- Card hints appear cleaner under the rules text — you'll see 'Cards in your graveyard: 3' or 'Can't attack (Pacifism)' without stray formatting
- Seat tiles now display the monarch, the initiative, blessings, land drops with allowance (like Azusa's 3), and an 'out' badge for eliminated players
- Creatures show damage dealt this turn; phased-out permanents appear ghosted; opponent auras on your creatures show who controls them; spells cast for X display 'X=5' on the stack
- Revealed library tops (like from Courser of Kruphix) show on the board and can be played as normal land drops
- Target and yes/no prompts now tell you which card is asking and highlight it on the stack

## 2026-09-18 — a72de00

Token art and card rules text render properly, the game you are in is a link you can reload or share, and card art and printings come from bundled data instead of live lookups.

**Fixes**
- Token creature art now displays correctly instead of showing as text
- Card rules text now displays formatting correctly, including italics and special characters

**Changes**
- Your current game is now in the URL, so you can bookmark or reload to get back to your board
- New Copy link button in the board header shares an account-free live link with friends
- Leaving or pausing a game takes you to History where you can Rejoin or Resume
- Card art and printings load instantly from bundled data instead of live lookups, and work even when Scryfall is down

## 2026-09-18 — ed70330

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

## 2026-09-18 — a3ce74e2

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

## 2026-09-18 — ed881d3f

Fixed stretched card art on hover and a mana-payment bug, tidied up the battlefield with stacked piles, gave tokens real card art, and added this changelog so you will see what changed after every update.

**Fixes**
- Card hover preview no longer stretches out of proportion
- Floating mana is offered again instead of being silently spent by AutoPay

**Changes**
- Battlefield: matching permanents (tokens, basic lands) now stack into one counted pile
- Tokens now show their real card art, with your own and each deck's override picks
- A small "what's new" notice appears in the lobby after each update
