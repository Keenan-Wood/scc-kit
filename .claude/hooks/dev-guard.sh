#!/usr/bin/env bash
# This repository's guard while developing the kit (registered in .claude/settings.json).
# The kit's own guard (src/scc_kit/data/templates/scc-guard.sh) runs unchanged, in its strict
# mode (SCC_GUARD_STRICT=1: every ask, whatever your guard.strict setting). Its blocks stand;
# its "ask" answers (commands it can't fully read, and every PowerShell command that names an
# SCC command) become blocks too, with its reason for Claude, and so does any failure of the
# guard: no prompts while developing, and nothing let through that it would stop or ask about.
# Claude rewrites such a command so the guard can read it, or leaves it to you.
# To test the full guard live here, prompts included: create .claude/full-guard (git-ignored)
# and this runs the guard alone; delete it to go back. Users' projects get the full guard from
# `scc init` (a scratch project set up that way shows it exactly as they do).
guard=${CLAUDE_PROJECT_DIR:-.}/src/scc_kit/data/templates/scc-guard.sh
if [[ -e ${CLAUDE_PROJECT_DIR:-.}/.claude/full-guard ]]; then exec bash "$guard"; fi
out=$(SCC_GUARD_STRICT=1 bash "$guard")   # strict: every ask (users' default asks fewer)
rc=$?
if (( rc == 2 )); then exit 2; fi    # blocked (the reason is on stderr)
if (( rc != 0 )); then
  echo "Blocked by this repository's dev guard (.claude/hooks/dev-guard.sh): the SCC kit guard failed (exit $rc), so the command was stopped to be safe." >&2
  exit 2
fi
[[ -z $out ]] && exit 0              # allowed
why=${out#*\"permissionDecisionReason\": \"}
why=${why%\"*}
why=${why//\\\\/$'\001'}; why=${why//\\\"/\"}; why=${why//$'\001'/\\}   # undo json_str's escapes
echo "Blocked by this repository's dev guard (.claude/hooks/dev-guard.sh), where the guard would ask: $why Rewrite the command so the guard can read it in full (for example no command name made at run time, and long text written with a file tool rather than a heredoc), or leave it to the user." >&2
exit 2
