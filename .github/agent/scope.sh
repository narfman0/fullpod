#!/usr/bin/env bash
# What an agent's change may not touch, judged on git objects alone (no
# checkout), by the gate (gate.sh), by the review job and round 2's fix job
# before anything of round 1 is checked out, by `finish` before it lands or
# hands off (land.sh), and for the fork's commits of an engine fix. Sourced:
#
#   scope_refused <base> <tip> [server|engine]
#       Prints one line per refused entry of `git diff <base> <tip>` and
#       returns 1 when there is any; returns 0 and prints nothing otherwise.
#       The lane is the product's: only the engine lane may move the pin.
#
# It fails closed (#129): base and tip must both be commits, the tip must
# descend from the base (a history unrelated to main's has no diff worth
# reading, and an empty merge-base used to mean an empty diff, so "in
# scope"), and a git error refuses rather than lists nothing.
#
# Refused: anything under .github/ (the workflows and the scripts that judge
# the agents), .claude/ and .agents/ (settings, hooks and skills a later
# agent would run), .mcp.json (servers a later agent would start), CLAUDE.md,
# CLAUDE.local.md, AGENTS.md, HERMES.md, .hermes.md, .cursorrules, .cursor/,
# GEMINI.md, .gemini/, .codex/, opencode.json, .opencode/, .windsurfrules,
# .vscode/tasks.json and .envrc (instructions, settings and commands of
# every later agent or editor; #131), the same agent
# configuration in any directory below the root (a nested CLAUDE.md or
# .claude/ is read when an agent works there; #127); what deploys and what
# builds the image (deploy.sh, Dockerfile*, .dockerignore, fly*.toml,
# engine/setup-engine.sh: a promotion and the monthly cold build run them
# with the Fly token); engine/mage.pin outside the engine lane (it chooses
# the fork commit every build runs); a new path that the base's .gitignore
# ignores (.agent/, .venv/, node_modules/, .env: where the jobs put the
# trusted issue and the installs, which a commit would replace on checkout);
# any symlink or submodule (a `.github` symlink or a link out of the tree is
# a path the prefix check would miss). Renames are off: with them a moved
# `.github/x` lists only its new path (#124).
scope_refused() {
  local base="${1:-}" tip="${2:-}" lane="${3:-}" bad=0 meta path dst status raw added rules gitdir rc
  if [ -z "$base" ] || [ -z "$tip" ] ||
    ! git rev-parse -q --verify "$base^{commit}" >/dev/null ||
    ! git rev-parse -q --verify "$tip^{commit}" >/dev/null; then
    echo "refused: the change cannot be judged: '$base'..'$tip' is not a pair of commits"
    return 1
  fi
  if ! git merge-base --is-ancestor "$base" "$tip"; then
    echo "refused: $tip does not descend from $base (a history unrelated to the one it was cut from)"
    return 1
  fi
  raw=$(mktemp) added=$(mktemp) rules=$(mktemp -d)
  # shellcheck disable=SC2064 # the paths are fixed now
  trap "rm -rf '$raw' '$added' '$rules'; trap - RETURN" RETURN
  if ! git diff --no-renames --no-ext-diff --no-textconv --raw -z "$base" "$tip" >"$raw"; then
    echo "refused: git could not diff $base..$tip"
    return 1
  fi
  while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
    # meta: ":<src mode> <dst mode> <src sha> <dst sha> <status>"
    dst=$(cut -d' ' -f2 <<<"$meta")
    status=$(cut -d' ' -f5 <<<"$meta")
    [ "$status" != A ] || printf '%s\0' "$path" >>"$added"
    case "$path" in
      .github | .github/* | .claude | .claude/* | .agents | .agents/* | .mcp.json | \
        CLAUDE.md | CLAUDE.local.md | AGENTS.md | HERMES.md | .hermes.md | .cursorrules | .cursor | .cursor/* | \
        GEMINI.md | .gemini | .gemini/* | .codex | .codex/* | opencode.json | .opencode | .opencode/* | \
        .windsurfrules | .vscode/tasks.json | .envrc | \
        */.claude | */.claude/* | */.mcp.json | */CLAUDE.md | */CLAUDE.local.md | */AGENTS.md | \
        */HERMES.md | */.hermes.md | */.cursorrules | */.cursor | */.cursor/* | \
        */GEMINI.md | */.gemini | */.gemini/* | */.codex | */.codex/* | */opencode.json | */.opencode | */.opencode/* | \
        */.windsurfrules | */.vscode/tasks.json | */.envrc)
        echo "refused: $path (agent configuration and the workflows are the owner's)"; bad=1; continue ;;
      deploy.sh | Dockerfile* | .dockerignore | fly*.toml | engine/setup-engine.sh)
        echo "refused: $path (what builds and deploys the image is the owner's)"; bad=1; continue ;;
      engine/mage.pin)
        if [ "$lane" != engine ]; then
          echo "refused: $path (only the engine lane moves the pin)"; bad=1; continue
        fi ;;
    esac
    case "$dst" in
      120000) echo "refused: $path (a symlink)"; bad=1 ;;
      160000) echo "refused: $path (a submodule)"; bad=1 ;;
    esac
  done <"$raw"
  # New paths the base ignores, by the base's own .gitignore files (not the
  # tip's, which the change could rewrite), with no checkout: the rules are
  # written out to a directory of their own and git reads them there.
  if [ -s "$added" ]; then
    if ! git ls-tree -r -z --name-only "$base" >"$raw"; then
      echo "refused: git could not list $base"
      return 1
    fi
    while IFS= read -r -d '' path; do
      case "$path" in
        .gitignore | */.gitignore)
          mkdir -p "$rules/$(dirname "$path")"
          git show "$base:$path" >"$rules/$path" || { echo "refused: git could not read $base:$path"; return 1; } ;;
      esac
    done <"$raw"
    gitdir=$(git rev-parse --absolute-git-dir)
    rc=0
    (cd "$rules" && git --git-dir="$gitdir" --work-tree="$rules" -c core.excludesFile=/dev/null \
      check-ignore --no-index -z --stdin <"$added" >"$raw") || rc=$?
    case "$rc" in
      0)
        while IFS= read -r -d '' path; do
          echo "refused: $path (a path the base ignores: where the jobs put the issue and the installs)"
        done <"$raw"
        bad=1 ;;
      1) ;;
      *) echo "refused: git could not read the base's ignore rules"; return 1 ;;
    esac
  fi
  return "$bad"
}
