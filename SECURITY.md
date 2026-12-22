# Security

Please report a vulnerability privately, through GitHub's
[private vulnerability reporting](https://github.com/narfman0/fullpod/security/advisories/new)
for this repository, not in a public issue. Include what you found, how to
reproduce it, and what it lets someone do.

What counts: anything on the server (`server/`), the web client (`web/`),
the deployment (`Dockerfile`, `fly*.toml`, `deploy.sh`) or the GitHub
workflows (`.github/`) that lets someone read what they shouldn't (another
player's hand, decklists, email or account), act as someone else, spend
someone else's credit, or take the box down cheaply. The engine itself is
XMage; issues in it belong upstream at magefree/mage unless they come from
this project's fork (`narfman0/mage`, branch `fullpod`).

Please don't test against the hosted box with other people's accounts or
games, and don't send automated load to it. A local server (`make server`,
see `README.md`) reproduces everything.
