# CI accounts on dev: mint the `ci` and `ci-guest` tokens, rotate the two secrets

Owner-only, on the box (nothing here is code). The deploy job's smoke and
pod now run `--private` (`docs/multiplayer-pods.md` "Visibility"), but
`FULLPOD_SMOKE_TOKEN` is still the owner's access token, so the "Smoke"
games are still the owner's games until the token is a CI account's.

1. Allowlist `ci@<your domain>` (Admin → allowlist) and sign in as it once
   (magic link, or invite it to a table); it is a `friend`, CPU seats
   only, no LLM budget needed.
2. Account sheet → personal access tokens → mint one labelled `deploy-dev
   smoke`; set it as the `FULLPOD_SMOKE_TOKEN` repo secret.
3. The `ci-guest` account already exists for the pod
   (`FULLPOD_SMOKE_GUEST_TOKEN`); check it is not the owner's either.
4. Revoke the owner's old token from the Account sheet.
5. Next dev deploy: two games in the `ci` account's History, none in the
   owner's, both badged private. Then delete this file.
