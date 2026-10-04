// The lobby's REST shapes: tables (pods), history, features, account, admin,
// server status — generated from the server's response shapes (`make types`,
// openapi.d.ts).
import type { components } from "./openapi";

type S = components["schemas"];

/** Who may see a game or table: public = anyone signed in (open, replay,
 *  watch with hands hidden); private = only the people at it and the owner
 *  (docs/multiplayer-pods.md "Visibility"). */
export type Visibility = S["TableView"]["visibility"];
/** The `POST /api/games` body: your seat, 1–3 opponents, a name, who may watch. */
export type GameCreate = S["GameCreate"];
/** The table's rules: free mulligans, who goes first (`models.TableRules`). */
export type TableRules = S["RulesView"];
export type TableSeat = S["TableSeat"];
export type TableView = S["TableView"];
/** An open table you may join without the code: the host invited you, follows you, or has played with you. */
export type OpenTable = S["OpenTable"];
export type GameSummary = S["GameSummary"];
/** A page of History: rows and the cursor for the next page (null on the last). */
export type Games = S["Games"];
/** The Spectate tab: public games running now, and the public ones that finished recently (docs/spectate.md). */
export type Spectate = S["Spectate"];
/** A game's after-action report for one seat (docs/game-review.md). */
export type Review = S["Review"];
export type ReviewTurn = S["ReviewTurn"];
/** A review you paid for, with the game's row while its logs exist. */
export type MyReview = S["MyReview"];
export type GameInfo = S["GameInfo"];
export type ResumeState = S["ResumeState"];
export type Features = S["Features"];
export type FeatureFlag = S["FeatureFlag"];
export type Me = S["Me"];
/** The balance LLM features draw down, and what each one costs (docs/credits.md). */
export type Credits = S["Credits"];
export type CreditEntry = S["CreditEntry"];
/** The plans sheet and one plan on it (docs/plans.md). */
export type Plans = S["Plans"];
export type Plan = S["Plan"];
export type CreditAccount = S["CreditAccount"];
/** A playmat choice, and an account's mat preferences (docs/board-ui.md "Playmats"). */
export type MatChoice = S["MatChoice"];
export type MatPrefs = S["MatPrefs"];
export type AdminUser = S["AdminUser"];
export type ServerVersion = S["ServerVersion"];
/** How much of what the engine implements the card index resolves (`preprocess.py coverage`). */
export type CardCoverage = S["CardCoverage"];
export type ServerStatus = S["ServerStatus"];
/** One promotion, player-facing (`docs/changelog.md`). */
export type ChangelogEntry = S["ChangelogEntry"];
export type UsageSummary = S["UsageSummary"];
export type AccessToken = S["AccessToken"];
/** Another account as the lobby shows it (docs/share-replays.md): no email, no role. */
export type Person = S["Person"];
/** Who you follow, and the people you have sat at a table with. */
export type People = S["People"];
/** One person's history as you may see it. */
export type PersonGames = S["PersonGames"];
