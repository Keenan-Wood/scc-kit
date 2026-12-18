#!/usr/bin/env bash
# SCC kit guard for Claude Code (scc-kit @@VERSION@@; `scc init` replaces this file).
#
# A PreToolUse hook on Bash and PowerShell commands ("onFailure": "block"). It stops Claude from
# running, by accident or on a second, slightly different try, a command that reaches the SCC or
# changes the job record, the settings or the installed kit: a guard rail for an agent that means
# well, not a sandbox. Claude Code's deny rules (Bash(ssh *), ...) come first; this adds what they
# miss: other spellings (paths, letter case, .exe), command strings other programs run (bash -c,
# wsl, cmd /c, PowerShell, eval, xargs, find -exec), text a shell reads, and the PowerShell tool.
# - block (exit 2): ssh, scp, rsync, qsub, qdel and the like; scc submit, fetch, ... and config
#   set|edit; GIT_SSH*, RSYNC_RSH, core.sshCommand, parallel -S; writing or (un)installing the kit.
# - ask in both modes: text a shell reads names one, or a command name made at run time in a
#   command naming one ($(which ssh) h); scc run by xargs or parallel; encoded PowerShell.
# - ask in strict mode only (guard.strict, the user's own setting): what it can't read (a command
#   name in a variable, an unclosed quote), and a command naming the guard's settings.
export LC_ALL=C
set -f

PROGS=" ssh scp sftp sshfs ssh-copy-id rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls plink pscp psftp putty scc-submit scc-env scc-task "
SCC_ACTS=" submit session queue fetch cancel watch task keepalive cluster init extension _jobs "
JOBS_WRITE=" watch start update acct mark-fetched cancel register "
# the installed kit: its uv tool environment and launcher, the extension, a project's kit files
PROTECT_RE='uv/tools/scc-kit|[.]local/bin/scc[^a-z0-9_.-]|extensions/local[.]scc-status|site-packages/scc_kit|(^|[^a-z0-9_-])[.]claude/?([*?[ ]|hooks|skills/?([*?[ ]|scc-jobs)|[.]scc-kit[.]json|settings)'
# (and Claude Code's settings, which run the guard: .claude/settings.json, .claude/settings.local.json)
KIT_WHY="changes the installed SCC kit or the settings that run its guard, which only the user changes (uv tool install, scc init; the Edit tool asks about settings)"
WRITERS=" rm mv touch chmod chown truncate dd patch tee unzip tar python python3 node perl ruby del erase rd rmdir ri ni sc ac mi rni clc remove-item move-item new-item rename-item set-content add-content clear-content out-file tee-object "
COPIERS=" cp ln install copy cpi copy-item "   # (only to the kit: copied from it, it's read)
HARD="" SOFT="" RUNS=0 NAMED=0 READS=0 FED=0 CHECKS=0 PSD=-1   # (PSD: the depth read as PowerShell)

# The lexer, in awk (fast, under macOS's bash 3.2 too). A token a line: TYPE, FLAGS, VALUE in lower
# case, VALUE. W a word (Q quoted, R made at run time: $x, $( )); O, I a redirection's target and
# source; H a here-string; M a here-document, D its body (after the S ending its line); S, P (a
# pipe) end a command; U an unclosed quote; N the text names an SCC command (in lower case, as
# typed: not "the SSH setup"); then after B each $( ), ` ` and <( ) body (arithmetic: its $( )).
# mode=text: N alone; mode=ps (PowerShell): W [IO.File]::WriteAllText(...) and the like into the
# installed kit. Z ends the output.
# shellcheck disable=SC2016  # awk's program: its $ are awk's
LEXER='
BEGIN { SQ = "\047"; BT = "`"; RS = "\001"
  RUN = "^[^ \t\n;&|()<>$`\"\\\\#" SQ "]+"; RUNDQ = "^[^\"\\\\$`]+"
  P = "ssh|scp|sftp|sshfs|ssh-copy-id|rsync|sshpass|autossh|mosh|qsub|qdel|qalter|qmod|qrsh|qlogin|qhold|qrls|plink|pscp|psftp|putty|scc-submit|scc-env|scc-task"
  A = "submit|session|queue|fetch|cancel|watch|task|keepalive|cluster|init|extension|_jobs"; O = "(-[^ \t\n]*[ \t\n]+)*"
  SCC = "(scc|scc-kit|scc_kit)[ \t\n]+" O "(" A "|config[ \t\n]+" O "(set|edit))"
  NAMES = "[^a-z0-9_.-](" P "|" SCC ")[^a-z0-9_-]|git_ssh|GIT_SSH|rsync_rsh|RSYNC_RSH|core[.]ssh[cC]ommand|scc_kit[.]jobs[ \t\n]+" O "(watch|start|update|acct|mark-fetched|cancel|register)[^a-z0-9_-]"
  PWRITE = "write(all)?(text|lines|bytes)|append(all)?(text|lines)|::(create|delete|move|copy)"
  GUARD = "guard[-?*[][s?*[][t?*[]|[/~][.]c[*?[]|[.]config/[s*?[][c*?[][c*?[]|[.]config/?[ \t\n;&|)]" }
{ src = src (NR > 1 ? RS : "") $0 }
END { s = src
  if (mode == "settings" || mode == "ps") { g = tolower(s); gsub(/\\/, "/", g); gsub(/["`^]/, "", g); gsub(SQ, "", g)
    if (mode == "ps") { print (g ~ protect && g ~ PWRITE ? "W" : "-"); print ps(s); print "Z"; exit }
    if (g ~ GUARD || s ~ /GUARD_STRICT/) print "G"; print "Z"; exit }
  gsub(/\r/, "", s)                          # \ newline joins lines (not after an escaped \: \\)
  if (!index(s, "\\\\\n")) gsub(/\\\n/, "", s)         # (else by hand: an odd run of \ before it)
  else { r = ""; while ((j = index(s, "\\\n"))) { for (k = j; k > 1 && substr(s, k - 1, 1) == "\\"; k--) ;
      r = r substr(s, 1, (j - k) % 2 ? j + 1 : j - 1); s = substr(s, j + 2) }; s = r s }
  v = " " s " "; gsub(/\\[nrt]/, " ", v); gsub(/["`^\\\r${}()]/, "", v); gsub(SQ, "", v)
  if (v ~ NAMES) print "N\t-\t"; if (mode == "text") { print "Z"; exit }
  lex(s); for (k = 0; k < nq; k++) { print "B\t-\t"; lex(q[k]) }; print "Z\t-\t" }
function emit(t, f, v) { gsub(/\t/, " ", v); gsub(/\n/, "\036", v); print t "\t" (f == "" ? "-" : f) "\t" tolower(v) "\t" v }
function flush(   f) {
  if (have) { f = (wq ? "Q" : "") (wr ? "R" : "")
    emit(rd == 1 ? "O" : rd == 2 ? "I" : hs ? "H" : "W", f, w); rd = 0; hs = 0 }
  w = ""; have = 0; wq = 0; wr = 0 }
function unclosed() { if (!un) emit("U", "", ""); un = 1 }
function sep(x) { flush(); rd = 0; hs = 0; emit(x, "", "") }   # a command ends (S, or P a pipe)
function lex(t,    n, i, c, c2, j, k) {
  n = length(t); i = 1; w = ""; have = 0; wq = 0; wr = 0; rd = 0; hs = 0; nd = 0; un = 0; nf = 0
  while (i <= n) {
    if (match(substr(t, i, 256), RUN)) { w = w substr(t, i, RLENGTH); have = 1; i += RLENGTH; continue }
    c = substr(t, i, 1); c2 = substr(t, i + 1, 1)
    if (c == "\\") { if (c2 != "\n") { w = w c2; have = 1; wq = 1 }; i += 2 }     # (\ newline: joined)
    else if (c == SQ) { j = index(substr(t, i + 1), SQ); have = 1; wq = 1
      if (!j) { unclosed(); w = w substr(t, i + 1); i = n + 1 } else { w = w substr(t, i + 1, j - 1); i += j + 1 } }
    else if (c == "\"") i = dq(t, i)
    else if (c == BT || c == "$" && c2 == "(" || (c == "<" || c == ">") && c2 == "(") {
      w = w (c == "<" || c == ">" ? "<()" : "$()"); i = sub_at(t, i); have = 1; wr = 1 }
    else if (c == "$" && c2 ~ /[a-zA-Z0-9_@*#?!${"-]/ || c == "$" && c2 == SQ) { w = w c; have = 1; wr = 1; i++ }
    else if (c == "#" && !have) { j = index(substr(t, i), "\n"); i = j ? i + j - 1 : n + 1 }
    else if (c == " " || c == "\t") { flush(); i++ }
    else if (c == "\n") { sep("S"); if (nd) i = docs(t, i + 1); else i++ }
    else if (c == "|") { if (c2 == "|") { sep("S"); i += 2 } else { sep("P"); i += (c2 == "&") ? 2 : 1
      while (substr(t, i, 1) ~ /[ \t\n]/) i++ } }                   # (a newline after | continues it)
    else if (c == "(" && c2 == "(" && (k = close_pair(t, i, "(", ")")) && substr(t, k - 1, 1) == ")") {
      sep("S"); subs_in(substr(t, i + 2, k - i - 3)); i = k + 1 }                     # (( arithmetic ))
    else if (c == "(" && have && nf < 16 && w !~ /^(if|then|else|elif|do|while|until|time|!|\{)$/ &&
             ((k = close_pair(substr(t, i, 4096), 1, "(", ")")) > 2 || !k && nf++ < 0)) {   # x=(a b),
      subs_in(substr(t, i + 1, k - 2)); w = w substr(t, i, k); i += k }      # ^(re|ge), @(glob): words
      # (read to their close within 4 KB; past 16 unclosed, ( ends the word: in BSD awk, substr()
      # measures the whole text at each call, so a long scan is quadratic there)
    else if (c == ";" || c == "&" || c == "(" || c == ")") { sep("S"); i++ }
    else if (c == "<" || c == ">") {
      if (have && !wq && w ~ /^[0-9]+$/) { w = ""; have = 0 } else flush()
      if (c == "<" && c2 == "<" && substr(t, i + 2, 1) == "<") { hs = 1; i += 3 }
      else if (c == "<" && c2 == "<") { j = delim(t, i + 2); if (j) { dl[nd] = DL; dqd[nd] = DLQ; ddash[nd++] = DLDASH; emit("M", "", ""); i = j } else i += 2 }
      else { rd = (c == ">") ? 1 : 2; i += (c2 == ">" || c2 == "&" || c2 == "|") ? 2 : 1 } }
    else { w = w c; have = 1; i++ } }
  flush(); emit("S", "", ""); if (nd) docs(t, n + 1) }
function dq(t, i,    n, k, c, c2) {
  n = length(t); have = 1; wq = 1
  for (k = i + 1; k <= n; ) {
    if (match(substr(t, k, 256), RUNDQ)) { w = w substr(t, k, RLENGTH); k += RLENGTH; continue }
    c = substr(t, k, 1); c2 = substr(t, k + 1, 1)
    if (c == "\"") return k + 1
    if (c == "\\") { if (c2 != "\n") w = w (c2 ~ /[$`"\\]/ ? "" : c) c2; k += 2 }
    else if (c == BT || c == "$" && c2 == "(") { k = sub_at(t, k); w = w "$()"; wr = 1 }
    else { if (c == "$" && c2 ~ /[a-zA-Z0-9_@*#?!${-]/) wr = 1; w = w c; k++ } }
  unclosed(); return n + 1 }
function sub_at(t, i,    k, n, b) {      # the $( ), $(( )), <( ) or ` ` at i: its body queued (an
  n = length(t)                          # arithmetic one: its substitutions); the index after it
  if (substr(t, i, 1) == BT) { for (k = i + 1; k <= n && substr(t, k, 1) != BT; k++) if (substr(t, k, 1) == "\\") k++
    b = substr(t, i + 1, k - i - 1); gsub(/\\`/, "`", b) }
  else { k = close_pair(t, i + 1, "(", ")"); b = substr(t, i + 2, k - i - 2) }
  if (!k || k > n) { unclosed(); k = n + 1; b = substr(t, i + 2) }
  if (substr(t, i, 3) == "$((" && substr(t, k - 1, 1) == ")") subs_in(b); else q[nq++] = b
  return k + 1 }
function close_pair(t, p, o, c,    d, k, x, n, j) {   # the c closing the o at p (quotes, here-documents)
  n = length(t)
  for (k = p; k <= n; k++) { x = substr(t, k, 1)
    if (x == "\\") k++
    else if (x == SQ || x == BT) { j = index(substr(t, k + 1), x); if (!j) return 0; k += j }
    else if (x == "\"") { k = close_dq(t, k); if (!k) return 0 }
    else if (x == "<" && o == "(" && substr(t, k + 1, 1) == "<" && substr(t, k + 2, 1) != "<") { j = skip_doc(t, k + 2); if (j) k = j }
    else if (x == "#" && substr(t, k - 1, 1) ~ /[ \t\n;(]/ && substr(t, k - 2, 1) != "\\") {
      j = index(substr(t, k), "\n"); if (!j) return 0; k += j - 1 }                 # (a comment)
    else if (x == o) d++
    else if (x == c && --d == 0) return k }
  return 0 }
function close_dq(t, p,    k, x, n, j) {
  n = length(t)
  for (k = p + 1; k <= n; k++) { x = substr(t, k, 1)
    if (x == "\\") k++
    else if (x == "\"") return k
    else if (x == "$" && substr(t, k + 1, 1) == "(") { k = close_pair(t, k + 1, "(", ")"); if (!k) return 0 }
    else if (x == BT) { j = index(substr(t, k + 1), BT); if (!j) return 0; k += j } }
  return 0 }
function delim(t, i,    c, k, n) {        # a here-document delimiter at i (after <<): DL, DLQ (quoted),
  n = length(t); DL = ""; DLQ = 0; DLDASH = 0   # DLDASH (<<-); the index after it, 0 if none (1<<4)
  if (substr(t, i, 1) == "-") { DLDASH = 1; i++ }
  while (substr(t, i, 1) == " " || substr(t, i, 1) == "\t") i++
  c = substr(t, i, 1); if (c !~ /[a-zA-Z_"\\]/ && c != SQ) return 0
  while (i <= n) { c = substr(t, i, 1)
    if (c == SQ || c == "\"") { k = index(substr(t, i + 1), c); if (!k) break; DL = DL substr(t, i + 1, k - 1); DLQ = 1; i += k + 1 }
    else if (c == "\\") { DL = DL substr(t, i + 1, 1); DLQ = 1; i += 2 }
    else if (c ~ /[a-zA-Z0-9_.+:\/@%,-]/) { DL = DL c; i++ }
    else break }
  return i }
function skip_doc(t, i,    j, n, line) {   # the last index of the here-document at i (after <<), or 0
  if (!(i = delim(t, i))) return 0
  n = length(t); if (!(j = index(substr(t, i), "\n"))) return 0; i += j
  while (i <= n) { j = index(substr(t, i), "\n"); line = j ? substr(t, i, j - 1) : substr(t, i)
    if (DLDASH) sub(/^\t+/, "", line)
    if (line == DL) return j ? i + j - 2 : n
    if (!j) return 0; i += j }
  return 0 }
function docs(t, i,    k, n, j, line, body, ok) {   # the bodies of the here-documents of a line
  n = length(t)
  for (k = 0; k < nd; k++) { body = ""; ok = 0
    while (i <= n) { j = index(substr(t, i), "\n"); line = j ? substr(t, i, j - 1) : substr(t, i); i = j ? i + j : n + 1
      if (ddash[k]) sub(/^\t+/, "", line)
      if (line == dl[k]) { ok = 1; break }
      body = body line "\n" }
    emit("D", dqd[k] ? "Q" : "", body)
    if (!ok) q[nq++] = body                     # unterminated: read as commands too
    else if (!dqd[k]) subs_in(body) }
  nd = 0; return i }
function subs_in(t,    i, n, c) {            # text whose $( ) and ` ` run (a here-document, arithmetic)
  n = length(t)
  for (i = 1; i <= n; i++) { c = substr(t, i, 1)
    if (c == "\\") i++
    else if (c == BT || (c == "$" || c == "<" || c == ">") && substr(t, i + 1, 1) == "(") i = sub_at(t, i) - 1 } }
function ps(s,    a, n, k, p, j, r, q, b) {  # PowerShell text, for the lexer: a here-string (@"..."@) one
  gsub(/\r\n/, "\n", s)                      # quoted word; <# #> out; ( a word of its own (not $( ));
  while (match(s, "@[\"" SQ "][ \t]*\n")) {   # $x=CMD spaced; \ a path separator; ` (its escape) and its
    q = substr(s, RSTART + 1, 1); p = RSTART + RLENGTH - 1      # line ends out; { } separators; & as call
    j = index(substr(s, p), "\n" q "@"); if (!j) break
    b = substr(s, p + 1, j - 2); gsub(q, "", b); s = substr(s, 1, RSTART - 1) q b q substr(s, p + j + 2) }
  gsub(/<#([^#]|#+[^#>])*#+>/, " ", s); gsub(/\$\(/, "\002", s); gsub(/\(/, " (", s); gsub(/\002/, "$(", s)
  gsub(/\$[A-Za-z_][A-Za-z0-9_:]*[-+*\/%?]?=/, "& ", s)
  gsub(/`"/, "", s); gsub(/`\n/, " ", s); gsub(/`/, "", s); gsub(/\\/, "/", s); gsub(/[{}]/, " ; ", s); gsub(/\r/, "\n", s)
  n = split(s, a, "&"); r = a[1]; for (k = 2; k <= n; k++) r = r "& call " a[k]
  return r }
'

block() { # WHAT [WHY]
  echo "Blocked by the SCC kit guard (.claude/hooks/scc-guard.sh): \`$1\` ${2:-contacts the SCC or changes the job record}. The user runs these commands themselves (see .claude/skills/scc-jobs/SKILL.md): suggest it to them instead." >&2
  exit 2
}
unreadable() { block "(unreadable)" "couldn't be read by the guard (${1:-awk failed}), so it was stopped to be safe"; }
soft() { [[ -n $SOFT ]] || SOFT=$1; }        # an ask in strict mode only
hard() { [[ -n $HARD ]] || HARD=$1; }        # an ask in both modes
names() { # TEXT names one (each such name has ss, sc, sf, rs, mo, q, pl, pu or _ssh: a glob first)
  [[ $1 == *[sS][sScCfF]* || $1 == *[qQ]* || $1 == *[rR][sS]* || $1 == *[mM][oO]* || $1 == *[pP][lLuU]* ]] || return 1
  local f; f=$(printf '%s\n' "$1" | awk -v mode=text "$LEXER"); [[ $f == *Z ]] || unreadable; [[ $f == N* ]]
}
base() { b=$1; [[ ${#b} -lt 400 && $b == *[/\\]* ]] && b=${b##*[/\\]}; b=${b%.exe}; }   # B: a program's name
kit_path() { [[ $1 == *scc* || $1 == *.claude* ]] || return 1; local t="${1//\\//} "; [[ $t =~ $PROTECT_RE ]]; }

check_text() { # DEPTH TEXT: every command in TEXT, its substitutions and the here-documents it reads;
  # READS then says whether any of them reads commands from its input (1 a shell, 2 cmd/PowerShell)
  local depth=$1 typ flg val orig pin=0 nm=0 t r z=0 DOCQ="" PL="" PLD=0 PREAD=0 TREADS=0 fed0=$FED   # (DOCQ: who
  local -a W=() WO=() F=() HS=()        # reads each here-document; PL, PLD: a pipeline, its documents)
  if (( depth > 4 || ++CHECKS > 200 )); then hard "it nests command strings too deeply to follow"; return 0; fi
  while IFS=$'\t' read -r typ flg val orig; do
    (( SECONDS > 20 )) && block "(too long)" "couldn't be checked in time (the hook has 30 s), so it was stopped to be safe: split it into shorter commands"
    case $typ in
      W) W+=("$val"); WO+=("$orig"); F+=("$flg"); PL+=" $orig";;
      O) kit_path "$val" && block "> $val" "$KIT_WHY";;
      I) [[ $val == "<()" ]] && pin=2;;                       # bash < <(...): reads a command's output
      H) HS+=("$orig");;
      M) (( nm++ ));;
      D) r=${DOCQ:0:1}; DOCQ=${DOCQ:1}; [[ $r == [12] ]] || continue; val=${orig//$'\036'/$'\n'}
         [[ $r == 1 ]] && check_text "$(( depth + 1 ))" "$val"
         [[ $r == 2 ]] && names "$val" && hard "a program reads commands from a here-document naming one that reaches the SCC";;
      U) soft "it has an unclosed quote or substitution";;
      N) NAMED=1;;
      S|P|B) command_end; pin=0; if [[ $typ == P ]]; then pin=1; else pipe_end; fi;;
      Z) z=1;;
    esac
  done < <(printf '%s\n' "$2" | awk "$LEXER")    # (no <<<: Git Bash hangs on one of about 64 KB)
  (( z )) || unreadable
  command_end; pipe_end
  READS=$TREADS
}

pipe_end() { # a pipeline ends: if something in it reads commands from the pipe, its text is checked
  (( PREAD )) && names "$PL" && hard "a program reads commands from a pipe whose text names one that reaches the SCC"
  PREAD=0; PL=""; PLD=0
}

command_end() { # the command in W: check it; what it reads (a pipe, here-strings) if it reads commands
  local h
  (( ${#W[@]} )) || { for (( ; nm > 0; nm-- )); do DOCQ+="0"; done; return 0; }
  READS=0; FED=$fed0
  check_cmd 0 "${#W[@]}"
  if (( READS )); then
    (( READS > TREADS )) && TREADS=$READS
    (( pin )) && PREAD=1; (( pin == 2 )) && RUNS=1
    if (( pin && PLD )); then                  # cat <<EOF | bash: the pipeline's documents are read
      DOCQ=${DOCQ:0:${#DOCQ}-PLD}; for (( h = 0; h < PLD; h++ )); do DOCQ+="$READS"; done
    fi
    for h in ${HS[@]+"${HS[@]}"}; do
      h=${h//$'\036'/$'\n'}
      if (( READS == 1 )); then check_text "$(( depth + 1 ))" "$h"; elif names "$h"; then hard "a program reads commands naming one that reaches the SCC"; fi
    done
  fi
  for (( ; nm > 0; nm-- )); do DOCQ+="$READS"; PLD=$(( PLD + 1 )); done   # who reads its documents
  W=(); WO=(); F=(); HS=()
}

check_cmd() { # I E: the simple command W[I..E-1] (lower case; F: flags)
  local i=$1 e=$2 b t k m vo j pc=0
  while (( i < e )); do                      # assignments, then wrappers with their options (as typed)
    t=${W[i]}
    if [[ $t == [a-z_]*=* && ${t%%=*} != *[!a-z0-9_]* ]]; then check_assign "$t"; (( i++ )); continue; fi
    base "$t"
    case $b in
      sudo|doas) vo=" -u -g -h -p -r -t -C -D -T -U --user --group --host --prompt --role --type --chdir --close-from --command-timeout --other-user ";;
      env) vo=" -u -C -P --unset --chdir ";; timeout|gtimeout) vo=" -s -k --signal --kill-after ";;
      nice) vo=" -n --adjustment ";; ionice) vo=" -c -n -p --class --classdata --pid ";;
      chrt|taskset) vo=" -c -p --cpu-list --pid ";; stdbuf) vo=" -i -o -e --input --output --error ";;
      time) vo=" -f -o --format --output ";; exec) vo=" -a ";; caffeinate) vo=" -t -w ";;
      xargs) vo=" -I -J -L -R -S -n -P -s -d -E -a --arg-file --delimiter --max-args --max-lines --max-procs --max-chars --process-slot-var "; FED=1;;
      parallel) vo=" -j -I -a -n -L -C --colsep --arg-file --jobs --joblog --results --tmpdir --workdir --delay --timeout --retries --tag-string --halt --load --memfree --nice "; FED=1;;
      uv|uvx|pipx)                              # uv [options] run|tool run, uvx, pipx run: options, then the command
        vo=" --with --with-editable --with-requirements --python -p --project --directory --from --spec --group --only-group --no-group --extra --no-extra --package --env-file --index --index-url --extra-index-url --default-index --find-links -f --config-file --cache-dir --color --exclude-newer "
        m=$i; [[ $b == uvx ]] || for (( m++; m < e; m++ )); do [[ ${W[m]} == -* ]] || break; [[ $vo == *" ${WO[m]} "* ]] && (( m++ )); done
        case $b:${W[m]}:${W[m+1]} in uvx:*|*:run:*) i=$m;; uv:tool:run) i=$(( m + 1 ));; *) break;; esac;;
      "\$()") (( depth == PSD && ! pc )) && return 0; RUNS=1; soft "its command name is made at run time"; (( i++ )); continue;;
      function) (( i += 2 )); continue;;
      command) [[ ${W[i+1]} == -v ]] && return 0; vo=" ";;
      nohup|setsid|unbuffer|chronic|busybox|builtin|coproc|then|do|else|elif|if|while|until|'!'|'{'|start) vo=" ";;
      call) pc=1; vo=" ";;                     # (cmd's call; PowerShell's & is read as call)
      export|declare|typeset|local|readonly)    # (names and assignments, no command)
        for (( k = i + 1; k < e; k++ )); do [[ ${W[k]} == *=* ]] && check_assign "${W[k]}"; done; return 0;;
      *) break;;
    esac
    for (( i++; i < e; i++ )); do              # options, their values, a number (timeout 5)
      t=${W[i]}
      case $t in
        --) (( i++ )); break;;
        -*) m=${WO[i]#-}; m=${m%%[uCP]*}           # (env -S, not in a value: -uSSH_AUTH_SOCK)
            if [[ $b == env && ( $m == *S* && $t != --* || $t == --split-string* ) ]]; then
              case $t in --split-string=*) t=${WO[i]#*=};; --*) t=${WO[i+1]};;            # env -S 'CMD'
                *) t=${WO[i]#*S}; [[ -z $t ]] && t=${WO[i+1]};; esac
              check_text "$(( depth + 1 ))" "$t"; return 0
            fi
            [[ $b == uv && ( $t == -m* || $t == --module* ) ]] && { check_python "$i" "$e"; return 0; }
            [[ $b == parallel && ( $t == -s* || $t == -[!-]*s* || $t == --ssh* || $t == --slf* ) ]] \
              && block "parallel -S" "has parallel run commands on other computers over ssh"
            [[ $vo == *" ${WO[i]} "* ]] && (( i++ ));;
        [0-9]*|.[0-9]*|'') ;;
        /*) [[ $b == start && $t != /*/* ]] || break;;
        *) break;;
      esac
    done
    if [[ $b == parallel ]]; then             # parallel: a command up to :::, or each argument after it
      for (( m = i; m < e; m++ )); do [[ ${W[m]} == :::* ]] && break; done
      if (( m == i )); then for t in "${WO[@]:m+1:e-m-1}"; do check_text "$(( depth + 1 ))" "$t"; done; READS=2
      elif (( m == i + 1 )) && [[ ${W[i]} == *' '* ]]; then check_text "$(( depth + 1 ))" "${WO[i]}"
      else check_cmd "$i" "$m"; fi
      return 0
    fi
  done
  (( i < e )) || return 0
  t=${W[i]}; base "$t"
  if (( depth == PSD && ! pc )) && [[ $t == [\$%?] || $t == \$* ]]; then   # (PowerShell: a value; %, ?: loops)
    [[ $t == \$env:* ]] && { k=${t#\$env:}; check_assign "${k%=}=x"; }         # ($env:GIT_SSH_COMMAND = ...)
    m=$e; [[ $t == \$*= ]] && m=$(( i + 1 ))                                    # $x = CMD ($x = 'text': a value)
    [[ ${W[i+1]} == = || ${W[i+1]} == [-+*/%?]= || ${W[i+1]} == '??=' ]] && m=$(( i + 2 ))
    [[ ${F[m]} != *Q* ]] && check_cmd "$m" "$e"
    return 0
  fi
  if [[ ${F[i]} == *R* && $b == *[\$\{\}]* || $b == *[*?%!]* || $b == ?*[[]* && $b != '[[' ]]; then   # made at run time
    RUNS=1; soft "its command name is made at run time"; return 0
  fi
  [[ $PROGS == *" $b "* ]] && block "$b"
  protect "$i" "$e" "$b"
  j=" ${W[*]:i:e-i} "
  case $b in
    scc|scc-kit|scc_kit) check_scc "$(( i + 1 ))" "$e";;
    python|python[23]*|py) check_python "$(( i + 1 ))" "$e";;
    uv|pip|pip3|pipx) pkg "$j";;
    code|code-insiders|codium|code.cmd)
      [[ $j == *install-extension* && ( $j == *scc-status* || $j == *.vsix* ) ]] \
        && block "$b --install-extension" "installs the SCC Jobs extension, which only the user changes";;
    git) [[ $j == *core.sshcommand* ]] && block "git core.sshCommand" "sets a remote shell for git";;
    bash|sh|zsh|dash|ksh|mksh|yash|ash|rbash|oksh|hush) check_shell "$(( i + 1 ))" "$e";;
    wsl)                                        # wsl -e CMD...; else its words go to its default shell
      for (( k = i + 1; k < e; k++ )); do
        case ${W[k]} in
          -e|--exec) check_cmd "$(( k + 1 ))" "$e"; return 0;;
          -d|--distribution|-u|--user|--cd|--shell-type|--distribution-id) (( k++ ));;
          --) (( k++ )); break;;  -*|'~') ;;  *) break;;
        esac
      done
      if (( k < e )); then                      # (its words joined: as they are, and quoted again)
        check_text "$(( depth + 1 ))" "${WO[*]:k:e-k}"; r=$READS
        j=""; for t in "${WO[@]:k:e-k}"; do [[ $t == *[!A-Za-z0-9_./:=@%+-]* ]] && t="'${t//\'/}'"; j+="$t "; done
        check_text "$(( depth + 1 ))" "$j"; (( r > READS )) && READS=$r
      else READS=1; fi;;
    su|runuser|script)
      for (( k = i + 1; k < e; k++ )); do
        [[ $b == script && ${W[k]} != -* ]] && break                          # (its command's own -c)
        case ${W[k]} in
          -c|-[a-z]*c|--command) check_text "$(( depth + 1 ))" "${WO[k+1]}"; return 0;;
          --command=*|-c?*) t=${WO[k]#*=}; check_text "$(( depth + 1 ))" "${t#-[cC]}"; return 0;;
          --) check_cmd "$(( k + 1 ))" "$e"; return 0;;
        esac
      done
      if [[ $b == script ]]; then               # (BSD: script [-aq] [-t time] FILE CMD...)
        for (( k = i + 1; k < e; k++ )); do [[ ${W[k]} == -t ]] && { (( k++ )); continue; }; [[ ${W[k]} == -* ]] || break; done
        check_cmd "$(( k + 1 ))" "$e"
      fi;;
    cmd)                                        # cmd /c TEXT (^ its escape); without, it reads its input
      for (( k = i + 1; k < e; k++ )); do [[ ${W[k]} == /[ckr] || ${W[k]} == //[ckr] ]] && break; done
      t="${WO[*]:k+1:e-k-1}"; t=${t//^/}; if (( k < e )); then check_text "$(( depth + 1 ))" "${t//\\//}"; else READS=2; fi;;
    powershell|pwsh)                            # -Command TEXT (the default), -File SCRIPT; - its input
      for (( k = i + 1; k < e; k++ )); do
        case ${W[k]} in
          -e|-ec|-en*) hard "PowerShell is given an encoded command, which the guard can't read"; return 0;;
          -f|-fi*) return 0;;
          -ex*|-ep|-w*|-in*|-ou*|-of|-if|-conf*|-ps*|-v*|-se*|-cu*) (( k++ ));;
          -c|-com*) (( k++ )); break;;  -*) ;;  *) break;;
        esac
      done
      if (( k < e )) && [[ ${W[k]} != - ]]; then ps_check "$(( depth + 1 ))" "${WO[*]:k:e-k}"; else READS=2; fi;;
    tmux|screen|iex|invoke-expression|start-process|saps|invoke-command|icm|start-job|sajb)
      names "${WO[*]:i:e-i}" && hard "$b is given a command naming one that reaches the SCC"
      [[ $b == iex || $b == invoke-expression ]] && READS=2                    # (its pipeline's text)
      [[ " ${F[*]:i+1:e-i-1} " == *R* ]] && { RUNS=1; soft "$b runs a command made when the command runs"; };;
    eval) [[ " ${F[*]:i+1:e-i-1} " == *R* ]] && { RUNS=1; soft "eval runs text made when the command runs"; }
          check_text "$(( depth + 1 ))" "${WO[*]:i+1:e-i-1}";;
    find)
      for (( k = i + 1; k < e; k++ )); do
        [[ ${W[k]} == -exec* || ${W[k]} == -ok* ]] || continue
        for (( m = k + 1; m < e; m++ )); do [[ ${W[m]} == ';' || ${W[m]} == + ]] && break; done
        check_cmd "$(( k + 1 ))" "$m"; k=$m
      done;;
    source|.) [[ -z ${W[i+1]} || ${W[i+1]} == /dev/stdin || ${W[i+1]} == - ]] && READS=1;;
  esac
  return 0
}

check_assign() { # NAME=value: a remote shell for git or rsync; parallel over ssh
  case $1 in
    git_ssh*=*|rsync_rsh=*) block "${1%%=*}=..." "sets a remote shell";;
    parallel=*-s*) block "PARALLEL=..." "has parallel run commands on other computers over ssh";;
  esac
}

check_scc() { # I E: scc's options, subcommand and config's action
  local k t sub="" act=""
  for (( k = $1; k < $2; k++ )); do
    t=${W[k]}; [[ $t == -* ]] && continue
    [[ ${F[k]} == *R* || $t == *[{}*?[]* ]] && t="?"
    if [[ -z $sub ]]; then sub=$t; else act=$t; break; fi
  done
  [[ $sub == init || $sub == extension ]] && block "scc $sub" "changes this project's or the user's setup, or installs software"
  [[ $SCC_ACTS == *" $sub "* ]] && block "scc $sub"
  [[ $sub == config && ( $act == set || $act == edit ) ]] && block "scc config $act" "changes this project's or the user's settings"
  (( FED )) && hard "scc is run by xargs or parallel, which add words from their input"
  [[ $sub == "?" || ( $sub == config && $act == "?" ) ]] && soft "scc's subcommand is filled in when the command runs"
}

check_python() { # I E: python's options: -m MODULE (scc_kit, scc_kit.jobs, pip), or not ours
  local k t
  for (( k = $1; k < $2; k++ )); do
    t=${W[k]}
    case $t in
      -m*|-[a-z]*m|--module*) t=${t#--module}; t=${t#=}; t=${t#-m}; [[ $t == -* || -z $t ]] && { (( k++ )); t=${W[k]}; }
           case $t in
             scc_kit|scc_kit.cli|scc_kit.__main__) check_scc "$(( k + 1 ))" "$2";;
             scc_kit.jobs) for (( k++; k < $2; k++ )); do [[ ${W[k]} == -* ]] || break; done   # its action
                           [[ ${F[k]} == *R* ]] && soft "scc_kit.jobs's action is filled in when the command runs"
                           [[ $JOBS_WRITE == *" ${W[k]} "* && " ${W[*]:k:$2-k} " != *" --check "* ]] && block "python -m scc_kit.jobs ${W[k]}"
                           (( FED )) && hard "scc_kit.jobs is run by xargs or parallel, which add words from their input";;
             pip) pkg " ${W[*]:k+1:$2-k-1} ";;
           esac
           return 0;;
      -x|-w) (( k++ ));;
      -*) ;;
      *) return 0;;
    esac
  done
}

check_shell() { # I E: a shell's words. With an option with a c in it (bash -c, -lc, +c), each word
  # that isn't an option is read as a command string, whatever the options take: the first in full,
  # the others unless a placeholder ("$f", {}); without, the script's name is checked; with -s or
  # no script, the shell reads commands from its input
  local k t b p="" first=1 c=0 s=0 r=0 n=0 o=1
  for (( k = $1; k < $2; k++ )); do
    t=${W[k]}
    if [[ $t == [-+]* && $t != *[!a-z+-]* && $t != -*-* && $t != [-+]norc && $t != [-+]rcfile ]]; then
      [[ $t == *c* ]] && c=1; [[ $t == *s* ]] && s=1; [[ $t == -*n* && $o == 1 ]] && n=1
    elif [[ $t != [-+]* && ${W[k-1]} != [-+][oO] ]]; then o=0                 # (a script's -n is its own)
    fi
    [[ $t == +* || $t == -o ]] && n=0                              # (-n: a syntax check, unless undone)
  done
  (( n && ! c )) && return 0
  for (( k = $1; k < $2; k++ )); do
    t=${W[k]}
    if (( c )); then
      [[ $t == --*=* ]] && t=${t#*=}
      [[ $t == [-+]* && $t != *' '* ]] && { p=$t; continue; }
      (( first )) || [[ ${F[k]} != *R* || $t == *' '* ]] || continue
      t=${WO[k]}; [[ $t == --*=* ]] && t=${t#*=}
      check_text "$(( depth + 1 ))" "$t"; (( READS > r )) && r=$READS
      # (a word after an option may be its value: zsh --emulate sh -c CMD, bash -o pipefail -c CMD)
      [[ $p == [-+]* && ( $p == -*-* || $p != *c* ) ]] || first=0; p=$t
    else
      case $t in
        -o|+o|--rcfile|--init-file|-rcfile|-init-file) (( k++ ));;
        -*|+*) ;;
        *) base "$t"; [[ ${F[k]} == *R* && $b == *[\$\<]* || $b == *[*?[]* ]] && { RUNS=1; soft "a shell runs a script made at run time"; }
           [[ $PROGS == *" $b "* ]] && block "${W[$1-1]##*/} $b"
           [[ $s == 1 || $t == /dev/stdin || $t == /dev/fd/0 || $t == /proc/self/fd/0 ]] && READS=1; return 0;;
      esac
    fi
  done
  READS=$r; (( ! c || first || s )) && READS=1
}

pkg() { # " WORDS ": uv tool, uv pip, pip or pipx replacing or removing the kit
  [[ $1 == *" install "* || $1 == *" uninstall "* || $1 == *" upgrade "* || $1 == *" update "* || $1 == *" reinstall "* ]] || return 0
  [[ $1 == *scc[-_]kit* || $1 == *" --all "* ]] && block "${1# }" "installs, upgrades or removes the SCC kit, which only the user changes"
  [[ ( $1 == *" tool "* || $1 == " pipx "* ) && ( $1 == *" ."* || $1 == *.whl* || $1 == *.tar.gz* ) ]] \
    && hard "it installs a tool from a folder or file, which may be the SCC kit (only the user changes it)"
}

protect() { # I E B: a command writing to the installed kit
  local k t j=" ${W[*]:$1+1:$2-$1-1} " sk=0
  [[ $WRITERS == *" $3 "* || $COPIERS == *" $3 "* || $3 == sed ]] || return 0
  case $3 in                                  # (these write only so: sed -i, tar x, an interpreter told to)
    sed) for t in "${WO[@]:$1+1:$2-$1-1}"; do [[ $t == -*i* && $t != --* || $t == --in-place* ]] && break; t=""; done
         [[ -n $t ]] || return 0
         [[ $j == *" -e"* || $j == *" -f"* || $j == *" --expression"* || $j == *" --file"* ]] \
           || for (( sk = $1 + 1; sk < $2; sk++ )); do [[ ${W[sk]} == -* ]] || break; done;;   # (its script)
    tar) [[ ${W[$1+1]} == *x* || $j == *" --extract"* || $j == *" --get"* ]] || return 0;;
    python|python3|node|perl|ruby)
      [[ $j == *write* || $j == *dump* || $j == *remove* || $j == *unlink* || $j == *rename* || $j == *rmtree* \
         || $j == *"'w"* || $j == *'"w'* || $j == *" -i"* || $j == *" -pi"* ]] || return 0;;
  esac
  for (( k = $1 + 1; k < $2; k++ )); do
    (( k == sk )) && continue
    [[ $3 == dd && ${W[k]} != of=* ]] && continue
    kit_path "${W[k]}" || continue
    [[ $COPIERS == *" $3 "* && $k -lt $(( $2 - 1 )) ]] && continue   # (copied from)
    block "$3 ${W[k]}" "$KIT_WHY"
  done
}

ps_check() { # DEPTH TEXT, PowerShell's: the lexer's ps mode makes it Bash's (its ps function), and
  # a $ word starting a statement is a value; .NET's file calls ([IO.File]::WriteAllText) into the
  # installed kit are blocked
  local d=$PSD t; PSD=$1
  t=$(printf '%s\n' "$2" | awk -v mode=ps -v protect="$PROTECT_RE" "$LEXER")   # W or -, the text, Z
  [[ $t == [W-]$'\n'*$'\n'Z ]] || unreadable
  [[ $t == W* ]] && block "(PowerShell)" "$KIT_WHY"
  t=${t#*$'\n'}; check_text "$1" "${t%Z}"; PSD=$d
}

guard_strict() { # strict mode (guard.strict): the user's own setting only. scc config set|edit --user
  # and scc init keep a copy of it, ~/.config/scc/guard-strict (in WSL, in the Windows profile too: a
  # folder opened in Windows runs its hook in Git Bash); the repository's dev guard sets SCC_GUARD_STRICT
  case ${SCC_GUARD_STRICT:-} in 1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|[Oo][Nn]) return 0;; esac
  local d
  for d in "${HOME:-}" "${USERPROFILE:-}"; do [[ -n $d && -e $d/.config/scc/guard-strict ]] && return 0; done
  return 1
}

json_command() { # CMD: the "command" string of the hook's JSON input, unescaped (in awk: bash
  # 3.2's ${s//a/b} is quadratic); a CR is kept, and the readers decide what it means
  local re='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"'
  [[ $1 =~ $re ]] || return 1
  CMD=${BASH_REMATCH[1]}
  [[ $CMD == *\\* ]] || return 0
  CMD=$(printf '%s' "$CMD" | LC_ALL=C awk '
    NR > 1 { printf "\n" }
    { gsub(/\\\\/, "\001"); gsub(/\\n/, "\n"); gsub(/\\t/, "\t"); gsub(/\\r/, "\r"); gsub(/\\"/, "\"")
      gsub(/\\\//, "/"); gsub(/\\[bf]/, " "); gsub(/\\u[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]/, " ")
      gsub(/\001/, "\\"); printf "%s", $0 } END { printf "x" }') || return 1
  CMD=${CMD%x}
}

input=$(cat)
tool_re='"tool_name"[[:space:]]*:[[:space:]]*"([^"]*)"'
if [[ $input =~ $tool_re ]]; then tool=${BASH_REMATCH[1]}; else tool=""; fi
[[ -z $tool || $tool == Bash || $tool == PowerShell ]] || exit 0
json_command "$input" || unreadable "unexpected hook input"
cmd=$CMD
STRICT=0; guard_strict && STRICT=1
if (( STRICT )) && [[ $(printf '%s\n' "$cmd" | awk -v mode=settings "$LEXER") == G* ]]; then   # (its GUARD)
  soft "it names the guard's own settings, which only the user changes (scc config set --user guard.strict)"
fi
SECONDS=0
if (( ${#cmd} > 65536 )); then                # too long to read in time: the text check alone
  names "$cmd" && hard "it is too long to check in full and names a command that reaches the SCC"
elif [[ $tool == PowerShell ]]; then ps_check 0 "$cmd"
else check_text 0 "$cmd"; fi
(( RUNS && NAMED )) && hard "it names a command that reaches the SCC and runs one it can't read (made at run time, or a command string)"
reason=$HARD; [[ -z $reason ]] && (( STRICT )) && reason=$SOFT
if [[ -n $reason ]]; then
  reason="The SCC kit guard couldn't tell whether this command reaches the SCC: $reason. Commands that contact the SCC are the user's to run."
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "%s"}}\n' "${reason//\"/\\\"}"
fi
exit 0
