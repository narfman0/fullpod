#!/usr/bin/env bash
# What an agent's change may not touch, judged on git objects alone (no
# checkout), by the gate (gate.sh), by `finish` before it lands or hands
# off (land.sh), and for the fork's commits of an engine fix. Sourced:
#
#   scope_refused <base> <tip>
#       Prints one line per refused entry of `git diff <base> <tip>` and
#       returns 1 when there is any; returns 0 and prints nothing otherwise.
#
# Refused: anything under .github/ (the workflows and the scripts that judge
# the agents), .claude/ and .agents/ (settings, hooks and skills a later
# agent would run), .mcp.json (servers a later agent would start), any
# symlink or submodule (a `.github` symlink or a link out of the tree is a
# path the prefix check would miss). Renames are off: with them a moved
# `.github/x` lists only its new path (#124).
scope_refused() {
  local base="$1" tip="$2" bad=0 meta path dst
  while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
    # meta: ":<src mode> <dst mode> <src sha> <dst sha> <status>"
    dst=$(cut -d' ' -f2 <<<"$meta")
    case "$path" in
      .github | .github/* | .claude | .claude/* | .agents | .agents/* | .mcp.json)
        echo "refused: $path (agent configuration and the workflows are the owner's)"; bad=1; continue ;;
    esac
    case "$dst" in
      120000) echo "refused: $path (a symlink)"; bad=1 ;;
      160000) echo "refused: $path (a submodule)"; bad=1 ;;
    esac
  done < <(git diff --no-renames --no-ext-diff --no-textconv --raw -z "$base" "$tip")
  return "$bad"
}
