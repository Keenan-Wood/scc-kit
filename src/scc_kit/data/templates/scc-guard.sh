#!/usr/bin/env bash
# SCC kit guard for Claude Code (scc-kit @@VERSION@@; `scc init` replaces this file).
#
# A PreToolUse hook on Bash (and PowerShell) commands, registered in .claude/settings.json with
# "onFailure": "block", so a guard that can't run blocks the command instead of allowing it.
# For each command it answers:
# - block (exit 2, with the reason for Claude): the command reaches the SCC, changes the job
#   record, or changes the settings: ssh, scp, sftp, rsync, qsub, qdel (and the other SGE
#   commands that act), the engine scripts (scc-submit, scc-env, scc-task), `scc submit|
#   session|queue|fetch|cancel|watch|task|keepalive|cluster|init|extension`, `scc config
#   set|edit`. However they are spelled: any path (~/.local/bin/scc, C:\...\ssh.exe) or letter
#   case (Git Bash and macOS find SSH as ssh), launcher (uv run, uv run -m, uvx, python3.x -I
#   -m scc_kit, wsl.exe -e, bash -c '...', cmd //c, a shell reading a here-document, env,
#   timeout, xargs and parallel whatever their options, parallel's command strings, every
#   find -exec ...), options before the subcommand (scc config --user set), line continuations
#   (CRLF too) and comments; and parallel -S (or PARALLEL=-S), which runs commands over ssh.
# - ask (Claude Code asks the user): it can't tell. An unclosed quote; a command name, or scc's
#   subcommand, made at run time ($(which scc) submit, scc $(cat x), scc "$CMD", scc {}, a
#   glob); scc run by xargs or parallel, which add words from their input; a command string for
#   tmux, screen, su or PowerShell that names one of those commands; text piped into a shell
#   (or wsl, cmd, PowerShell, parallel) that names one; or such a name left as an unquoted
#   argument of a program the guard doesn't follow (a tripwire). For the PowerShell tool,
#   whose syntax differs, the tripwire alone.
#   That is strict mode (guard.strict = true in the user's own scc settings: see guard_strict).
#   By default the guard is relaxed: it asks only when the command's text names a command that
#   reaches the SCC ($(which scc) submit, echo 'scc submit x' | bash), and leaves what it merely
#   can't read (a command name in a variable, scc $(cat x), an unclosed quote) to Claude Code's
#   permission rules. Blocks are the same in both.
# - allow (exit 0): the permission rules decide. Quoted text, and here-documents read by
#   anything but a shell, are data: grep -E 'ssh|rsync' and git commit -m "fix ssh" pass.
# Each command is read as the guard read it before 1.3.2, split into commands where a substitution
# starts and ends. With a $( ), ` `, ${ } or $[ ] in it, it's read again (time allowing), with
# each substitution part of the word it's in (FOO=$(x) is an assignment, scc $(x) a subcommand
# made at run time). The stricter answer stands: text after a close one reading misread is still
# read as commands by the other. Line continuations and carriage returns get readings of their own.
# It is a guard rail, not a sandbox: code Claude writes can still do anything when it runs
# (see the README's Claude Code section and .claude/skills/scc-jobs/SKILL.md).
export LC_ALL=C                    # byte-wise strings: several times faster (review C2-5)
set -f                             # no file names from a pattern, wherever a word is split

BLOCKED=" ssh scp sftp sshfs rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls "
BLOCKED+="plink pscp psftp putty "                                 # (PuTTY's, on Windows)
BLOCKED+="scc-submit scc-env scc-task scc-lib.sh "                 # single spaces: matched as ' NAME '
HARD=" ssh scp sftp sshfs rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls "
HARD+="plink pscp psftp putty "       # (not the engine's scripts: shellcheck .../scc-submit is common)
SCC_REMOTE=" submit session queue fetch cancel watch task keepalive cluster _jobs "
SCC_SETUP=" init extension "
SCC_NAMES=" scc scc-kit scc_kit "     # the kit's command, however it's named
RUN_TIME='*[{}$`%?*[]*'               # a word with these is filled in when the command runs: a
                                      # variable, a substitution ($( ) or ` `), a placeholder, a glob
RUN_TIME_ARG='*[{}$`%]*'              # the same, but a glob: as an argument, more likely files
FED=0                                 # 1 while the command is run by xargs or parallel
SPLIT=0                               # 1: substitutions split commands (the reading before 1.3.2)
HARD_ASK=0                            # 1: an ask that stands in relaxed mode too
CMD_C_RE='^/?(/[a-z](:[a-z]+)?)*/[ckr]'  # cmd's /c, /r or /k (//c from Git Bash), after other switches
# PowerShell started (where a command starts) with an encoded command: -e, -ec, -en..., past its
# other options and their plain values (not Get-Command pwsh -ea 0, nor -Command "... -e ...")
PS_ENCODED_RE='(^|[;&|(]|[[:cntrl:]])[[:space:]]*([^[:space:];&|]*[/\\])?([Pp][Oo][Ww][Ee][Rr][Ss][Hh][Ee][Ll][Ll]|[Pp][Ww][Ss][Hh])(\.[Ee][Xx][Ee])?([[:space:]]+-[A-Za-z]+([[:space:]]+[A-Za-z0-9]+)?)*[[:space:]]+-([Ee]|[Ee][Cc]|[Ee][Nn][A-Za-z]*)([[:space:]]|$)'
JOBS_WRITE=" watch start update acct mark-fetched cancel register "
# programs whose arguments are data (the tripwire leaves them alone)
DATA=" echo printf cat head tail less more grep egrep fgrep rg ag ack sed awk gawk cut sort uniq "
DATA+="wc tr diff cmp comm jq yq ls stat file which type whereis where findstr command man help info git test [ "
DATA+="[[ touch mkdir cp mv rm ln chmod tee basename dirname realpath readlink date sleep true "
DATA+="false read cd pushd popd export unset local declare "
# programs that run a command string they are given
RUNNERS=" tmux screen su runuser "
HARD_RE='(^|[^A-Za-z0-9_.-])(ssh|scp|sftp|sshfs|rsync|sshpass|autossh|mosh|qsub|qdel|qalter|qmod|qrsh|qlogin|qhold|qrls|plink|pscp|psftp|putty|scc-submit|scc-env|scc-task|scc-lib\.sh)([^A-Za-z0-9_-]|$)'
HARD_RE+='|(^|[^A-Za-z0-9_.-])(scc|scc-kit|scc_kit)[[:space:]]+(-[^[:space:]]*[[:space:]]+)*'
HARD_RE+='(submit|session|queue|fetch|cancel|watch|task|keepalive|cluster|init|extension|config[[:space:]]+(-[^[:space:]]*[[:space:]]+)*(set|edit))([^A-Za-z0-9_-]|$)'
ci() { # WORDS -> CI: the words as a regex alternation, in either letter case
  local s=$1 c i k U=ABCDEFGHIJKLMNOPQRSTUVWXYZ L=abcdefghijklmnopqrstuvwxyz
  CI=""
  for (( i = 0; i < ${#s}; i++ )); do
    c=${s:i:1}
    if [[ $L == *"$c"* ]]; then k=${L%%"$c"*}; CI+="[$c${U:${#k}:1}]"
    elif [[ $c == ' ' ]]; then CI+='|'
    else CI+=$c; fi
  done
}
# Git Bash and macOS find SSH or Ssh.exe as ssh: the programs in any letter case, outside quotes
# (unquoted), and followed by a space, ; | & ), .exe or the end (not prose: "the SSH setup", SSH.md).
# scc's subcommands are read by Python, in lower case only.
ci "ssh scp sftp sshfs rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls plink pscp psftp putty"
HARD_CI_RE="(^|[^A-Za-z0-9_.-])($CI)([[:space:];|&)]|\.[eE][xX][eE]|\$)"
HARD_CMD_CI_RE="(^|[;&|(]|[[:cntrl:]])[[:space:]]*($CI)([[:space:];|&)]|\.[eE][xX][eE]|\$)"   # where a command starts
HARD_HIT=0                            # 1: hard_text matched (the text names an SCC command)
SCAN_LEFT=0; OVER=0; TIMEUP=0         # (read_all; TIMEUP: 20 s gone, the readings stop)
# Runs of characters that mean nothing to the reader they're in, taken at once rather than one at
# a time (each step of a loop costs about 0.1 ms under Git Bash). Unquoted; in "..."; in '...';
# and for sub_scan: a command, $'...', `...`, ${...}; for scan_subs and paren_end. (A \ in [...]
# is written twice: excluded whether the regex library reads it as itself or as an escape.)
RUN_WORD='^[^[:space:]|&;<>()$`\\"#'"'"']+'
RUN_DQ='^[^"`\\$]+'
RUN_SQ='^[^'"'"']+'
# shellcheck disable=SC2016  # $( is part of the regex, not an expansion
RUN_CMD='^[^[:space:];&|"`\\$(){}#<'"'"']+'
# shellcheck disable=SC1003  # the \\ is the regex's, before a quoted '
RUN_ANSI='^[^\\'"'"']+'
RUN_BQ='^[^\\`]+'
RUN_VAR='^[^}"`\\$'"'"']+'
RUN_SUBS='^[^`\\$]+'
RUN_PAREN='^[^()]+'
RUN_PARQ='^[^()\\"`$'"'"']+'
ARITH_CMT='(^|[[:space:]])#'
SH_OPT='^[-+][-A-Za-z0-9_]*(=[^[:space:]]*)?$'
SH_COPT='^[-+][A-Za-z]*c[A-Za-z]*$'      # (a bundle with -c in it; bash's -norc, -rcfile ... are none)
SH_CLONG='^[-+](norc|rcfile|restricted|protected)$'
SH_NLONG='^-(norc|noprofile|noediting|login|init-file)$'   # (bash's one-dash long names with an n: no -n)
SH_FLAG='^--(login|norc|noprofile|noediting|posix|verbose|restricted|debugger|debug|wordexp|dump-strings|dump-po-strings|help|version|protected|pretty-print|no-rcs|no-globalrcs|interactive|privileged|shinstdin)$'
RUN_BRK='^[^][]+'
# shellcheck disable=SC1003  # the \\ is the regex's, before a quoted ' ($'...', where \' is a ')
ANSI_STR='^[$]'"'"'([^\\'"'"']|\\.)*'"'"''
MAX_PARSE=65536                    # longer commands get only the tripwire over their whole text (Git
                                   # Bash: the densest 64 KB, 9,000 pipes into a shell, takes 20 s)
if (( BASH_VERSINFO[0] < 4 )); then MAX_PARSE=24576; fi   # bash 3.2 (macOS's /bin/bash) parses slower
ASK=""                             # the first reason to ask; a block wins over it

block() { # WHAT [WHY]
  echo "Blocked by the SCC kit guard (.claude/hooks/scc-guard.sh): \`$1\` ${2:-contacts the SCC or changes the job record}. The user runs these commands themselves (see .claude/skills/scc-jobs/SKILL.md): suggest it to them instead." >&2
  exit 2
}

ask() { [[ -n $ASK ]] || ASK=$1; }
ask_hard() { HARD_ASK=1; ASK=$1; }   # (relaxed mode keeps it: what the guard can't read at all)

to_lower() { # TEXT -> LOW, in ASCII lower case (bash 3.2, macOS's /bin/bash, has no ${x,,};
  # a variable, not output: a subshell for each word is slow under Git Bash)
  LOW=$1
  [[ $LOW == *[A-Z]* ]] && (( ${#1} <= 256 )) || return 0   # (no program's name is longer; a
                                                             # character at a time is slow)
  local s=$1 c i k U=ABCDEFGHIJKLMNOPQRSTUVWXYZ L=abcdefghijklmnopqrstuvwxyz
  LOW=""
  for (( i = 0; i < ${#s}; i++ )); do
    c=${s:i:1}
    if [[ $U == *"$c"* ]]; then k=${U%%"$c"*}; LOW+=${L:${#k}:1}; else LOW+=$c; fi
  done
}

norm_base() { # WORD -> NB: the program it names, as Windows and macOS find one: its last path
  # part (after / or \), in lower case, without .exe (no locals or further calls when it's lower
  # case already: this runs for most words, and each call is slow under Git Bash)
  NB=${1##*/}; NB=${NB##*\\}
  if [[ $NB == *[A-Z]* ]]; then to_lower "$NB"; NB=$LOW; fi
  NB=${NB%.exe}
}

check_assign() { # VAR=value: a remote shell for git or rsync, or ssh logins for parallel
  case $1 in
    GIT_SSH*=*|RSYNC_RSH=*) block "${1%%=*}=..." "sets a remote shell";;
    PARALLEL=*-S*|PARALLEL=*--ssh*|PARALLEL=*--slf*)
      block "PARALLEL=..." "has parallel run commands on other computers over ssh";;
  esac
  return 0
}

hard_text() { # TEXT names a command that reaches the SCC: in lower case anywhere (as 1.3.1), or
  # a program in another case outside quotes (SSH scc, SSH.exe). (Each name has ss, sc, sf, rs, mo,
  # q, pl or pu: a glob tells first, as bash builds the regex again at every =~, slowly in Git Bash.)
  # A match also keeps the ask it leads to in relaxed mode (HARD_HIT): the text names one.
  [[ $1 == *[sS][sScCfF]* || $1 == *[qQ]* || $1 == *[rR][sS]* || $1 == *[mM][oO]* || $1 == *[pP][lLuU]* ]] || return 1
  if [[ $1 =~ $HARD_RE ]]; then HARD_HIT=1; return 0; fi
  [[ $1 == *[A-Z]* ]] && (( ${#1} <= 8192 )) || return 1   # (unquoted copies once a quote: not long text)
  unquoted "$1"
  if [[ $UNQ =~ $HARD_CI_RE ]]; then HARD_HIT=1; return 0; fi
  return 1
}

hard_text_q() { # TEXT, a command string something runs (a runner's, PowerShell's, a here-string),
  # names one: as hard_text, or with quotes, backticks and \ taken out (S`sh, 'SSH', s\sh, scc
  # 'sub'mit): in lower case anywhere, a program in any case where a command starts (& 'SSH' scc).
  hard_text "$1" && return 0
  (( ${#1} <= 16384 )) && [[ $1 == *[\"\'\`\\]* ]] || return 1
  local t=${1//[\"\'\`\\]/}
  if [[ $t =~ $HARD_RE || $t =~ $HARD_CMD_CI_RE ]]; then HARD_HIT=1; return 0; fi
  return 1
}

unquoted() { # TEXT -> UNQ: without its '...' and "..." spans (each a space; an unclosed one runs
  # to the end)
  local t=$1 pre q
  UNQ=""
  while [[ $t == *[\"\']* ]]; do
    pre=${t%%[\"\']*}; UNQ+="$pre "; t=${t:${#pre}}
    q=${t:0:1}; t=${t:1}
    if [[ $t == *"$q"* ]]; then t=${t#*"$q"}; else t=""; fi
  done
  UNQ+=$t
}

named() { # TEXT names one, also with quotes, \ and the punctuation of substitutions taken out
  # ($(which scc) submit, s\sh, "s""sh", wsl scc 'sub'mit), in lower case then: prose in quotes
  # ("the SSH setup") isn't a command; or xargs or parallel with scc and a subcommand anywhere
  # (echo submit | xargs scc). (${x//a/b} is slow, under bash 3.2 above all: not past 16 KB.)
  hard_text "$1" && return 0
  (( ${#1} <= 16384 )) || return 1
  if [[ $1 =~ (^|[^A-Za-z0-9_.-])(xargs|parallel)([^A-Za-z0-9_-]|$) && $1 =~ (^|[^A-Za-z0-9_.-])(scc|scc-kit|scc_kit)([^A-Za-z0-9_-]|$) \
        && $1 =~ (^|[^A-Za-z0-9_.-])(submit|session|queue|fetch|cancel|watch|task|keepalive|cluster|init|extension)([^A-Za-z0-9_-]|$) ]]; then
    return 0
  fi
  [[ $1 == *[\"\'\`\$\(\)\{\}\\]* ]] || return 1
  local t=${1//[\"\'\`\$\(\)\{\}\\]/}
  [[ $t =~ $HARD_RE ]]
}

guard_strict() { # does the user want every ask (guard.strict), not only those for commands that
  # name an SCC command? Only the user's own settings count, never a project's, and any of these
  # saying so wins: SCC_GUARD_STRICT in the hook's environment (as scc reads its settings; the
  # repository's dev guard sets it), guard.strict = true in the user's scc settings, or, for a
  # folder opened in Windows, whose hook runs in Git Bash and can't see the settings in WSL, the
  # copy in the Windows profile (~/.config/scc/guard-strict), which only the user's own scc config
  # set|edit --user and scc init write. Read with no subshell.
  case ${SCC_GUARD_STRICT:-} in 1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|[Oo][Nn]) return 0;; esac
  local d
  for d in "${HOME:-}" "${USERPROFILE:-}"; do
    [[ -n $d && -e $d/.config/scc/guard-strict ]] && return 0
  done
  local f=${SCC_USER_CONFIG:-${XDG_CONFIG_HOME:-${HOME:-}/.config}/scc/config.toml} line table="" k v
  # (true, or a string scc reads as true: "true", 'yes', "1", "on"; keys in either kind of quotes)
  local re_table='^[[:space:]]*\[([^]]+)\][[:space:]]*$'
  local re_key='^[[:space:]]*([^=]+)=[[:space:]]*(true|\{.*\}|"""[^"]*"""|"[^"]*"|'"'[^']*'"')[[:space:]]*$'
  local re_inline='(^|[{,[:space:]])strict[[:space:]]*=[[:space:]]*(true|1|yes|on)([[:space:],}]|$)'
  [[ ${f:0:2} == \~/ ]] && f=${HOME:-}/${f:2}              # (as scc reads it)
  [[ -f $f && -r $f ]] || return 1
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line#$'\xef\xbb\xbf'}                         # (a UTF-8 byte order mark)
    line=${line%%#*}; line=${line%$'\r'}                 # (no # in these keys or values)
    if [[ $line =~ $re_table ]]; then table=${BASH_REMATCH[1]}; table=${table//[\"\'[:space:]]/}; continue; fi
    [[ $line =~ $re_key ]] || continue
    k=${BASH_REMATCH[1]}; v=${BASH_REMATCH[2]}
    k=${k//[\"\'[:space:]]/}; [[ -n $table ]] && k=$table.$k
    to_lower "${v//[\"\'[:space:]]/}"; v=$LOW            # (" true": scc strips it too)
    [[ $k == guard.strict && ( $v == true || $v == 1 || $v == yes || $v == on ) ]] && return 0
    [[ $k == guard && $v =~ $re_inline ]] && return 0    # guard = { strict = true }
  done < "$f"
  return 1
}

check_scc() { # the words after `scc`: subcommand, and config's action
  local w sub="" act=""
  for w in "$@"; do
    [[ $w == -* ]] && continue
    if [[ -z $sub ]]; then sub=$w; else act=$w; break; fi
  done
  [[ -n $sub && $SCC_REMOTE == *" $sub "* ]] && block "scc $sub"
  [[ -n $sub && $SCC_SETUP == *" $sub "* ]] \
    && block "scc $sub" "changes this project's or the user's setup, or installs software"
  if [[ $sub == config && ( $act == set || $act == edit ) ]]; then
    block "scc config $act" "changes this project's or the user's settings"
  fi
  # xargs and parallel add words from their input (with -I, -J or ::: wherever they like)
  (( FED )) && { ask "\`scc${sub:+ $sub}\` is run by xargs or parallel, which add words from their input"; return 0; }
  # shellcheck disable=SC2053  # $RUN_TIME is a pattern
  if [[ $sub == $RUN_TIME || $sub == :::* || ( $sub == config && $act == $RUN_TIME ) ]]; then
    ask "\`scc $sub${act:+ $act}\` is filled in when the command runs"
  fi
  return 0
}

check_module() { # python -m MODULE ARGS...
  local mod=$1 w; shift
  case $mod in
    scc_kit|scc_kit.cli|scc_kit.__main__) check_scc "$@";;
    scc_kit.jobs)
      for w in "$@"; do
        [[ $w == -* ]] && continue
        # shellcheck disable=SC2053  # $RUN_TIME is a pattern
        [[ $w == $RUN_TIME ]] && { ask "\`python -m scc_kit.jobs $w\` is filled in when the command runs"; break; }
        if [[ $w == cancel && " $* " == *" --check "* ]]; then break; fi   # read-only (C2-18)
        [[ -n $w && $JOBS_WRITE == *" $w "* ]] && block "python -m scc_kit.jobs $w"
        break
      done
      # (after the blocks) xargs and parallel add words from their input
      (( FED )) && ask "\`python -m scc_kit.jobs\` is run by xargs or parallel, which add words from their input";;
  esac
  return 0
}

takes_value() { # WRAPPER OPTION: does the wrapper's option take the next word as its value?
  case $1:$2 in
    sudo:-u|sudo:-g|sudo:-C|sudo:-p|sudo:-h|sudo:-D|sudo:-T|sudo:-r|sudo:-t|sudo:-U|sudo:--user|sudo:--group) return 0;;
    doas:-u|doas:-C|exec:-a|runuser:-u|runuser:-g|runuser:-G|runuser:--user|runuser:--group) return 0;;
    env:-u|env:--unset|env:-C|env:--chdir|env:-P) return 0;;
    strace:-o|strace:-e|strace:-p|strace:-s|strace:-u|ltrace:-o|ltrace:-e|ltrace:-p|ltrace:-u) return 0;;
    nice:-n|nice:--adjustment|ionice:-c|ionice:-n|ionice:-p|chrt:-p) return 0;;
    timeout:-s|timeout:--signal|timeout:-k|timeout:--kill-after) return 0;;
    stdbuf:-i|stdbuf:-o|stdbuf:-e|taskset:-c|taskset:--cpu-list|watch:-n|watch:--interval) return 0;;
    xargs:-[IJLPRSnEsda]|xargs:--max-args|xargs:--max-procs|xargs:--max-lines|xargs:--max-chars) return 0;;
    xargs:--delimiter|xargs:--arg-file|xargs:--eof|xargs:--process-slot-var) return 0;;
    parallel:-[jJIdEaLNnPSCs]|parallel:--jobs|parallel:--joblog|parallel:--results|parallel:--res|parallel:--colsep) return 0;;
    parallel:--tmpdir|parallel:--halt|parallel:--delay|parallel:--timeout|parallel:--retries|parallel:--arg-file) return 0;;
    parallel:--tagstring|parallel:--env|parallel:--load|parallel:--memfree|parallel:--nice|parallel:--workdir|parallel:--wd) return 0;;
    parallel:--block|parallel:--block-size|parallel:--termseq|parallel:--limit|parallel:--header|parallel:--rpl) return 0;;
    parallel:--trc|parallel:--transferfile|parallel:--tf|parallel:--return|parallel:--basefile|parallel:--bf) return 0;;
    parallel:--recstart|parallel:--recend|parallel:--memsuspend|parallel:--max-replace-args|parallel:--max-args) return 0;;
    parallel:--max-chars|parallel:--max-lines|parallel:--group-by|parallel:--profile|parallel:--arg-sep) return 0;;
    parallel:--arg-file-sep|parallel:--seqreplace|parallel:--compress-program|parallel:--decompress-program) return 0;;
  esac
  return 1
}

check_words() { # DEPTH WORD... : one simple command
  local depth=$1; shift
  local -a w=("$@")
  local n=${#w[@]} i=0 base t x o
  if (( depth > 6 )); then ask "it nests commands too deeply to follow"; return 0; fi
  while (( i < n )); do
    t=${w[i]}
    if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then check_assign "$t"; (( i++ )); continue; fi   # VAR=value
    norm_base "$t"; base=$NB                          # SSH, Ssh.exe, C:\...\ssh.exe: ssh
    case $base in
      sudo|doas|env|nohup|nice|time|exec|stdbuf|timeout|caffeinate|unbuffer|then|do|else|elif|if|while|until|'!'|'{'|'}'|setsid|ionice|chrt|taskset|coproc|busybox|runuser|chronic|strace|ltrace)
        (( i++ ))
        while (( i < n )); do
          t=${w[i]}
          if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then check_assign "$t"; (( i++ )); continue; fi
          if [[ $base == env ]]; then                   # env -S 'cmd args', -S'cmd', -iS, --split-string=cmd
            if [[ $t =~ ^-[i0v]*S(.*)$ ]]; then parse "$(( depth + 1 ))" "${BASH_REMATCH[1]} ${w[*]:i+1}"; return 0; fi
            if [[ $t == --s* && --split-string == "${t%%=*}"* ]]; then
              x=""; [[ $t == *=* ]] && x=${t#*=}
              parse "$(( depth + 1 ))" "$x ${w[*]:i+1}"; return 0
            fi
          fi
          case $t in
            --) (( i++ )); break;;
            -*) takes_value "$base" "$t" && (( i++ )); (( i++ ));;
            [0-9.]*) if [[ $base =~ ^(timeout|nice|chrt|taskset)$ ]]; then (( i++ )); else break; fi;;   # (timeout .5)
            *) break;;
          esac
        done
        continue;;
      function)                                       # function NAME { ...; }
        (( i += 2 )); continue;;
      watch)                                          # watch [-n S] CMD...: sh -c "CMD ..."
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          takes_value watch "${w[i]}" && (( i++ ))
          (( i++ ))
        done
        parse "$(( depth + 1 ))" "${w[*]:i}"; return 0;;
      flock)                                          # flock [opts] LOCK CMD... | LOCK -c 'CMD'
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          [[ ${w[i]} == -w || ${w[i]} == -E || ${w[i]} == --timeout || ${w[i]} == --conflict-exit-code ]] && (( i++ ))
          (( i++ ))
        done
        (( i++ ))                                     # the lock file or descriptor
        if [[ ${w[i]:-} == -c || ${w[i]:-} == --command ]]; then parse "$(( depth + 1 ))" "${w[i+1]:-}"; return 0; fi
        continue;;
      script)                                         # script -c 'CMD' [FILE]
        local k
        for (( k = i + 1; k < n; k++ )); do
          case ${w[k]} in
            -c|--command) parse "$(( depth + 1 ))" "${w[k+1]:-}"; return 0;;
            --command=*) parse "$(( depth + 1 ))" "${w[k]#--command=}"; return 0;;
            -*c) [[ ${w[k]} =~ ^-[A-Za-z]*c$ ]] && { parse "$(( depth + 1 ))" "${w[k+1]:-}"; return 0; };;
            -*c*) if [[ ${w[k]} =~ ^-[A-Za-z]*c(.+)$ ]]; then parse "$(( depth + 1 ))" "${BASH_REMATCH[1]}"; return 0; fi;;   # -c'CMD'
          esac
        done
        return 0;;
      cmd)                                            # cmd.exe /c CMD... (//c from Git Bash, /s/c, /cCMD)
        local k
        for (( k = i + 1; k < n; k++ )); do
          to_lower "${w[k]}"
          if [[ $LOW =~ $CMD_C_RE ]]; then                  # read as sh, but with cmd's rules: a \ is
            x="${w[k]:${#BASH_REMATCH[0]}} ${w[*]:k+1}"      # itself (C:\...\ssh.exe), ^ escapes (s^sh)
            x=${x//^/}; x=${x//@/}; x=${x//\\/\\\\}         # (and @, which only hides the echo; %X%
            x=${x//%/\$}; x=${x//!/\$}                      # and !X! are filled in when it runs: as $)
            parse "$(( depth + 1 ))" "$x"; return 0
          fi
        done
        return 0;;
      powershell|pwsh)                                # powershell -Command 'CMD' (the tripwire: its syntax isn't sh's)
        local k
        for (( k = i + 1; k < n; k++ )); do
          to_lower "${w[k]}"
          case $LOW in
            -e|-ec|-en*|-ea) ask_hard "PowerShell is given an encoded command, which the guard can't read"; return 0;;
            # a script file, or a command (its words then, with any after -File: -File x.ps1 -Command ...)
            -f|-fi|-fil|-file|-c|-co|-com*|-cwa) hard_text_q "${w[*]:k+1}" && ask "PowerShell is given a command that may reach the SCC"; return 0;;
            -*) ;;                                     # (a value taken for the command is only scanned)
            *) hard_text_q "${w[*]:k}" && ask "PowerShell is given a command that may reach the SCC"; return 0;;  # -Command is the default
          esac
        done
        return 0;;
      command|builtin)
        [[ ${w[i+1]:-} == -v || ${w[i+1]:-} == -V ]] && return 0    # only looks the name up
        (( i++ ))
        [[ ${w[i]:-} == -p ]] && (( i++ ))                          # command -p: the default PATH
        [[ ${w[i]:-} == -- ]] && (( i++ ))                          # command -- ssh ...
        continue;;
      call)                                           # cmd's call: its words are a command line
        parse "$(( depth + 1 ))" "${w[*]:i+1}"; return 0;;
      nix-shell)                                      # nix-shell --run CMD / --command CMD
        for (( x = i + 1; x < n; x++ )); do
          [[ ${w[x]} == --run || ${w[x]} == --command ]] && { parse "$(( depth + 1 ))" "${w[x+1]:-}"; return 0; }
        done
        return 0;;
      start)                                          # start ["title"] [/options] CMD (cmd's, Git
        x=$(( i + 1 ))                                # Bash's): CMD both after the first word and as
        while (( x < n )) && [[ ${w[x]} == /* && ${w[x]} != /*/* ]]; do (( x++ )); done   # it (a title)
        (( x < n )) && check_words "$(( depth + 1 ))" "${w[@]:x+1}"
        (( i = x )); continue;;
      eval)
        parse "$(( depth + 1 ))" "${w[*]:i+1}"; return 0;;
      xargs|parallel)                                 # CMD WORDS..., more words from its input
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          t=${w[i]}
          # -S, bundled (-kS) or abbreviated (--sshlog): logins on other computers
          if [[ $base == parallel && ( $t == -S* || $t =~ ^-[A-Za-z0-9]+S || $t == --ssh* || $t == --slf* ) ]]; then
            block "parallel $t" "runs commands on other computers over ssh"
          fi
          takes_value "$base" "$t" && (( i++ ))
          (( i++ ))
        done
        FED=1                                         # read by check_scc and check_module (after their blocks)
        if [[ $base == parallel ]]; then              # a shell runs its command words, joined (or with
          local -a cw=()                              # none, each argument; its input: the pipe check)
          while (( i < n )) && [[ ${w[i]} != :::* ]]; do cw+=("${w[i]}"); (( i++ )); done
          if (( ${#cw[@]} )); then parse "$(( depth + 1 ))" "${cw[*]}"
          else for t in "${w[@]:i}"; do [[ $t == :::* ]] || parse "$(( depth + 1 ))" "$t"; done; fi
          return 0
        fi
        continue;;                                    # xargs: its command, as any command
      find)                                           # every -exec CMD ... ; (or {} +)
        local j k
        for (( j = i + 1; j < n; j++ )); do
          if [[ ${w[j]} == -exec || ${w[j]} == -execdir || ${w[j]} == -ok || ${w[j]} == -okdir ]]; then
            for (( k = j + 1; k < n; k++ )); do
              [[ ${w[k]} == ';' || ( ${w[k]} == '+' && ${w[k-1]} == '{}' ) ]] && break
            done
            check_words "$(( depth + 1 ))" "${w[@]:j+1:k-j-1}"
            j=$k
          fi
        done
        return 0;;
      wsl)                                            # wsl -e CMD...: CMD runs; else (and after --)
        (( i++ ))                                     # the words go to the default shell, joined
        x=0
        while (( i < n )) && [[ ${w[i]} == -* || ${w[i]} == '~' ]]; do   # (~: start in the home folder)
          case ${w[i]} in
            -e|--exec) x=1; (( i++ )); break;;
            --) (( i++ )); break;;
            -d|--distribution|--distribution-id|-u|--user|--cd|--shell-type) (( i += 2 ));;
            *) (( i++ ));;
          esac
        done
        # (wsl "cd;scc" submit); and its words as they are, as 1.3.1 read them (wsl bash -c 'scc init')
        if (( ! x && i < n )); then parse "$(( depth + 1 ))" "${w[*]:i}"; fi
        continue;;
      bash|sh|zsh|dash|ksh|fish|csh|tcsh|mksh|yash|ash|rbash|oksh|hush)
        # Read strictly rather than shell by shell (each reads its options its own way: bash's
        # -posix, -norc and -rcfile F, ksh's -R F, zsh's -O): fish's -c and -C as fish reads them;
        # in csh and tcsh, -c takes the very next word; any other shell given an option word with
        # a c in it (-c, +c, -lc, -norc) runs a command string, so every word that isn't an option
        # (or comes after - or --) is read as one, its blocks and asks too (which one is the
        # command depends on options this can't model: bash -c -o pipefail CMD). -n isn't
        # trusted to run nothing (+o noexec undoes it).
        x=0; t=0
        (( i++ ))
        if [[ $base == fish ]]; then
          while (( i < n )) && [[ ${w[i]} == [-+]* ]]; do
            case ${w[i]} in
              --) (( i++ )); break;;
              --*=*) o=${w[i]%%=*}
                     if [[ --command == "$o"* || --init-command == "$o"* ]]; then
                       parse "$(( depth + 1 ))" "${w[i]#*=}"; x=1
                     fi;;
              --*) if [[ --command == "${w[i]}"* || --init-command == "${w[i]}"* ]]; then
                     parse "$(( depth + 1 ))" "${w[i+1]:-}"; x=1; (( i++ ))
                   elif [[ --debug == "${w[i]}"* || --debug-output == "${w[i]}"* || --features == "${w[i]}"* \
                           || --profile == "${w[i]}"* || --profile-startup == "${w[i]}"* || --debug-stack-frames == "${w[i]}"* ]]; then
                     (( i++ ))                                         # (their value)
                   fi;;
              -*) o=${w[i]#-}
                  while [[ -n $o ]]; do                                # -ic CMD, -c'CMD', -dall
                    case ${o:0:1} in
                      c|C) if [[ -n ${o:1} ]]; then parse "$(( depth + 1 ))" "${o:1}"
                           else parse "$(( depth + 1 ))" "${w[i+1]:-}"; (( i++ )); fi
                           x=1; break;;
                      d|f|D|p|o) [[ -n ${o:1} ]] || (( i++ )); break;;
                    esac
                    o=${o:1}
                  done;;
            esac
            (( i++ )); continue
          done
          (( x )) && return 0
          continue
        fi
        if [[ $base == csh || $base == tcsh ]]; then
          while (( i < n )) && [[ ${w[i]} == [-+]* ]]; do
            [[ ${w[i]} == -*c* ]] && { parse "$(( depth + 1 ))" "${w[i+1]:-}"; return 0; }
            (( i++ ))
          done
          continue
        fi
        for (( t = i; t < n; t++ )); do
          [[ ${w[t]} =~ $SH_COPT && ! ${w[t]} =~ $SH_CLONG ]] && { x=1; break; }
        done
        t=0                                                            # (t: -n in force, below)
        if (( x )); then
          # The command is the first word that isn't an option or maybe an option's value (one
          # with an o, O, R or T in it, or a long one but bash's flags: -o pipefail, -Oc extglob,
          # --rcfile F, zsh --emulate sh, ksh -R F), each read in full. The words after it are the
          # script's arguments: their blocks and hard asks stand (one could still be the command,
          # under an option this doesn't know), their other asks don't (sh -c '...' _ "$f").
          local opt=1 found=0 val=0 keep kh
          for (( ; i < n; i++ )); do
            if (( opt )) && [[ ${w[i]} == - || ${w[i]} == -- ]]; then opt=0; continue; fi
            if (( opt )) && [[ ${w[i]} =~ $SH_OPT ]]; then
              (( found )) && continue
              if [[ ${w[i]} == --*=* ]]; then :                       # (its value in it)
              elif [[ ${w[i]} == --* ]]; then [[ ${w[i]} =~ $SH_FLAG ]] || (( val++ ))
              elif [[ ${w[i]} == [-+]rcfile || ${w[i]} == [-+]init-file ]]; then (( val++ ))
              else                                    # one word per o or O (ksh: R, T; zsh: o only)
                case $base in
                  ksh|mksh|oksh) o=${w[i]//[!oORT]/};;
                  zsh) o=${w[i]//[!o]/};;
                  *) o=${w[i]//[!oO]/};;
                esac
                (( val += ${#o} ))
              fi
              continue
            fi
            if (( ! found )); then
              parse "$(( depth + 1 ))" "${w[i]}"
              if (( val )); then (( val-- )); else found=1; fi
              continue
            fi
            keep=$ASK kh=$HARD_ASK
            parse "$(( depth + 1 ))" "${w[i]}"
            (( HARD_ASK > kh )) || ASK=$keep
          done
          return 0
        fi
        while (( i < n )) && [[ ${w[i]} == [-+]* ]]; do                # bash SCRIPT: its name
          case ${w[i]} in
            -|--) (( i++ )); break;;
            -o|+o|-O|+O|--rcfile|--init-file|-rcfile|-init-file) t=0; (( i++ ));;   # (their value)
            -*n*) [[ ${w[i]} =~ ^-[A-Za-z]+$ && ! ${w[i]} =~ $SH_NLONG ]] && t=1;;   # -n: a syntax check, unless
            +*) t=0;;                                                  # a later +n or -o undoes it
          esac
          (( i++ ))
        done
        (( t )) && return 0                                            # (bash -n scc-submit)
        continue;;                                                     # bash SCRIPT: check its name
      source|.)
        (( i++ )); continue;;
      uv)
        (( i++ ))
        # uv's own options come before its subcommand, some with a value (review C2-3)
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in
            --directory|--project|--config-file|--cache-dir|-p|--python|--color|--python-preference|--index|--default-index|--index-url|--extra-index-url|-f|--find-links|--allow-insecure-host) (( i++ ));;
          esac
          (( i++ ))
        done
        [[ ${w[i]:-} == tool ]] && (( i++ ))
        if [[ ${w[i]:-} == run ]]; then
          (( i++ ))
          while (( i < n )) && [[ ${w[i]} == -* ]]; do
            case ${w[i]} in
              -m|--module) check_module "${w[i+1]:-}" "${w[@]:i+2}"; return 0;;   # uv run -m MODULE
              --module=*) check_module "${w[i]#--module=}" "${w[@]:i+1}"; return 0;;
              --with|--from|--python|-p|--project|--directory|--group|--extra|--package|--env-file|--with-requirements|--with-editable|--index|--config-file|--cache-dir|--color) (( i++ ));;
            esac
            (( i++ ))
          done
        fi
        continue;;
      uvx|pipx)
        (( i++ ))
        [[ $base == pipx* && ${w[i]:-} == run ]] && (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in --from|--with|--python|-p|--spec) (( i++ ));; esac
          (( i++ ))
        done
        continue;;
      python|python3|python3.*|py|pypy|pypy3)
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          t=${w[i]}
          if [[ $t == -m ]]; then check_module "${w[i+1]:-}" "${w[@]:i+2}"; return 0; fi
          if [[ $t =~ ^-[A-Za-z]*m$ ]]; then check_module "${w[i+1]:-}" "${w[@]:i+2}"; return 0; fi
          if [[ $t =~ ^-m(.+)$ ]]; then check_module "${BASH_REMATCH[1]}" "${w[@]:i+1}"; return 0; fi
          if [[ $t == -c ]]; then return 0; fi
          [[ $t == -W || $t == -X ]] && (( i++ ))
          (( i++ ))
        done
        return 0;;
      git)                                            # a custom ssh command: -c core.sshCommand=..., git config
        local k sub=""
        for (( k = i + 1; k < n; k++ )); do
          t=${w[k]}
          if [[ $t == -c ]]; then
            [[ ${w[k+1]:-} == *[sS][sS][hH][cC]ommand* ]] && block "git with a custom ssh command" "sets a remote shell"
            (( k++ )); continue
          fi
          [[ $t == -C || $t == --git-dir || $t == --work-tree || $t == --namespace ]] && { (( k++ )); continue; }   # (their value)
          [[ $t == -c*[sS][sS][hH][cC]ommand* ]] && block "git with a custom ssh command" "sets a remote shell"
          [[ $t == -* ]] && continue
          [[ -z $sub ]] && sub=$t
          if [[ $sub == config && $t == *[sS][sS][hH][cC]ommand* ]]; then
            block "git config core.sshCommand" "sets a remote shell"
          fi
        done
        return 0;;
      scc|scc-kit|scc_kit)
        check_scc "${w[@]:i+1}"; return 0;;
      export|declare|typeset|readonly|local)          # their VAR=value words, as assignments
        for x in "${w[@]:i+1}"; do check_assign "$x"; done
        return 0;;
      *)
        x=${t##*/}                                         # (before a \ cuts it: $'\x73'cc, $'\163sh')
        [[ -n $base || -n $x ]] || return 0                # "" or a folder: not a command we know
        [[ $BLOCKED == *" $base "* ]] && block "$base"      # (first: %SystemRoot%\...\ssh.exe)
        # $CMD, ${a}h, "$(which scc)"; a name cut from inside a substitution at its last /,
        # which keeps the ), } or ` that closes it: "$(command -v ~/bin/scc)", ${X:-/bin/scc},
        # {ssh,scc}; and a glob: ~/bin/sc?, scc-sub* ([ and [[ are the test commands)
        if [[ ( $base == *['$)}`?*[']* || $x == *['$)}`?*[']* ) && $base != '[' && $base != '[[' ]]; then
          ask "its command name is made at run time"; return 0
        fi
        [[ $BLOCKED == *" $base "* ]] && block "$base"
        return 0;;
    esac
  done
  return 0
}

# The helpers below work on the calling parse()'s words, wq (1 = the word was quoted), word,
# have, wquote and redir: bash's locals are visible to the functions a function calls.
push() { # end the current word (a redirection's target is dropped: a file, not a command)
  if (( have )); then
    if (( redir )); then redir=0; else words+=("$word"); wq+=("$wquote"); fi
  fi
  word=""; have=0; wquote=0
}

simple() { # DEPTH: check words[] as one simple command, then start the next
  (( SECONDS > 20 )) && TIMEUP=1                   # (the hook has 30 s: the readings stop, see main)
  (( dpend < ${#docs[@]} )) && doc_reader
  if (( ${#words[@]} )); then
    check_words "$1" "${words[@]}"
    FED=$fed_in                                    # (set by check_words for what xargs runs)
    tripwire
    # a shell (or parallel, wsl, cmd) with no command of its own at the end of a pipe runs what
    # it reads: the pipeline's text before it, as for a here-document a shell reads (only the
    # tripwire: a pipe is common). Each part of the text is read once (pdone).
    if (( pin )) && reads_code; then
      pshell=1
      if (( pbar > pdone )) && hard_text "${s:pdone:pbar-pdone}"; then ask "a shell reads its commands from a pipe"; fi
      pdone=$pbar
    fi
  fi
  words=(); wq=(); redir=0
}

doc_reader() { # who reads the here-documents of the command that ends now (parse's docs, from
  # dpend): its words are all known now (<<EOF bash). 1: a shell, 2: cmd or PowerShell, or a ( )
  # or { } group (the tripwire), 0: anything else (data). The stricter of that and what the words
  # before the << said (bash <<EOF -c 'eval "$(cat)"').
  local kind=0 j d k
  if (( ! ${#words[@]} )) || [[ ${words[0]} == '}' ]]; then kind=2
  elif reads_code; then kind=$RC_KIND; fi
  for (( j = dpend; j < ${#docs[@]}; j++ )); do
    d=${docs[j]}; k=$kind
    [[ ${d:1:1} == 1 || ( ${d:1:1} == 2 && $k == 0 ) ]] && k=${d:1:1}
    docs[j]=${d:0:1}$k${d:2}
  done
  dpend=${#docs[@]}
}

reads_text() { # TEXT, a -c command string: does a shell start where a command does in it (quotes
  # out, past assignments and wrappers: 'true; b""ash', 'cat | /bin/sh', 'env bash', sh.exe), or
  # does it read /dev/stdin? (Not cd /opt/sh: there the shell's name is an argument.)
  local seg w sep='[;&|(){}]' IFS=$'\n'               # (a } in ${w//...} would end it)
  w=${1//[\"\']/}; w=${w//$sep/$'\n'}
  for seg in $w; do                                    # (set -f: no globbing)
    IFS=$' \t'
    # shellcheck disable=SC2086  # split into words on purpose
    set -- $seg
    while (( $# )); do
      norm_base "$1"
      case $NB in
        bash|sh|zsh|dash|ksh|fish|csh|tcsh|mksh|yash|ash|rbash|oksh|hush) return 0;;
        env|exec|command|sudo|doas|nohup|nice|time|stdbuf|setsid|timeout|busybox|-*|[0-9]*) shift;;
        *) [[ $1 =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] && { shift; continue; }; break;;
      esac
    done
    IFS=$'\n'
  done
  [[ $1 == */dev/stdin* || $1 == */proc/self/fd/0* ]]
}

reads_code() { # does words[] run its input as commands? A shell unless given -c (1.3.1 read a
  # here-document for any shell so), parallel with no command, wsl with none, cmd without /c,
  # PowerShell without a command or file; past wrappers (sudo -u me, timeout 5, {, wsl -e) and
  # their options. RC_KIND: 1 for sh syntax, 2 for cmd's or PowerShell's.
  case ${words[0]:-} in                                # a quick no for most commands after a |
    *[A-Z=/\\]*|sudo|doas|env|nohup|nice|time|exec|command|stdbuf|timeout|setsid|ionice|chrt|taskset) ;;
    caffeinate|unbuffer|'{'|'!'|then|do|else|elif|if|while|until|wsl|wsl.exe|parallel|source|.) ;;
    bash|sh|zsh|dash|ksh|fish|csh|tcsh|mksh|yash|ash|rbash|oksh|hush|busybox|*.exe|cmd|powershell|pwsh) ;;
    *) return 1;;
  esac
  local k=0 n=${#words[@]} b x
  RC_KIND=1
  while (( k < n )); do
    x=${words[k]}
    if [[ $x =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then (( k++ )); continue; fi
    norm_base "$x"; b=$NB
    case $b in
      sudo|doas|env|nohup|nice|time|exec|command|stdbuf|timeout|setsid|ionice|chrt|taskset|caffeinate|unbuffer|busybox|'{'|'!'|then|do|else|elif|if|while|until)
        (( k++ ))
        while (( k < n )); do
          x=${words[k]}
          case $x in
            -*) takes_value "$b" "$x" && (( k++ )); (( k++ ));;
            [0-9]*) if [[ $b =~ ^(timeout|nice|chrt|taskset)$ ]]; then (( k++ )); else break; fi;;
            *) if [[ $x =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then (( k++ )); else break; fi;;
          esac
        done;;
      wsl)                                        # wsl alone runs the default shell
        (( k++ ))
        while (( k < n )) && [[ ${words[k]} == -* || ${words[k]} == '~' ]]; do
          case ${words[k]} in
            -e|--exec|--) (( k++ )); break;;
            -d|--distribution|--distribution-id|-u|--user|--cd|--shell-type) (( k += 2 ));;
            *) (( k++ ));;
          esac
        done
        (( k < n )) || return 0;;
      *) break;;
    esac
  done
  (( k < n )) || return 1
  norm_base "${words[k]}"; b=$NB
  case $b in
    bash|sh|zsh|dash|ksh|fish|csh|tcsh|mksh|yash|ash|rbash|oksh|hush)
      local -a saved
      local k2
      # Read strictly too: an option with an s (-s, -is) reads the input whatever else; with a
      # c, the input is read only if one of its command words is itself such a reader (bash -c
      # bash), or if it has none (bash -norc: a long option); else the shell reads it (bash -x)
      x=0
      for (( k2 = k + 1; k2 < n; k2++ )); do
        if [[ ${words[k2]} =~ $SH_OPT ]]; then
          [[ ${words[k2]} == *s* ]] && return 0
          [[ ${words[k2]} =~ $SH_COPT && ! ${words[k2]} =~ $SH_CLONG ]] && x=1
        fi
      done
      (( x )) || return 0
      saved=("${words[@]}"); x=0
      for (( k2 = k + 1; k2 < ${#saved[@]}; k2++ )); do
        [[ ${saved[k2]} =~ $SH_OPT ]] && continue
        x=1
        # a shell where a command starts, anywhere in it, quotes taken out (bash -c 'true;
        # b""ash', 'cat | sh'), or /dev/stdin
        reads_text "${saved[k2]}" && return 0
        # shellcheck disable=SC2206  # its words, split (set -f: no file names from patterns)
        words=(${saved[k2]})
        if (( ${#words[@]} )) && reads_code; then words=("${saved[@]}"); return 0; fi
      done
      words=("${saved[@]}"); (( ! x ))
      return;;
    parallel)
      for (( k = k + 1; k < n; k++ )); do
        [[ ${words[k]} == -* ]] || return 1          # its command, or ::: arguments
        takes_value parallel "${words[k]}" && (( k++ ))
      done
      return 0;;
    cmd)
      RC_KIND=2
      for x in "${words[@]:k+1}"; do to_lower "$x"; [[ $LOW =~ $CMD_C_RE ]] && return 1; done
      return 0;;
    powershell|pwsh)
      RC_KIND=2
      for (( k = k + 1; k < n; k++ )); do
        to_lower "${words[k]}"
        case $LOW in
          -) return 0;;
          -c|-co|-com*|-cwa) [[ ${words[k+1]:-} == - ]]; return;;   # -Command -: its input
          -e|-ec|-en*|-ea|-f|-fi|-fil|-file) return 1;;
          -*) ;;
          *) return 1;;
        esac
      done
      return 0;;
    source|.)                                     # its input, or a file still to come (source <(...))
      [[ -z ${words[k+1]:-} || ${words[k+1]} == /dev/stdin || ${words[k+1]} == /dev/fd/0 || ${words[k+1]} == /proc/self/fd/0 ]];;
    *) return 1;;
  esac
}

tripwire() { # a hard name left as an unquoted argument of a program the guard doesn't follow
  local k=0 prog x raw nxt newer=1 fed=-1
  while (( k < ${#words[@]} )) && [[ ${words[k]} =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; do (( k++ )); done
  norm_base "${words[k]:-}"; prog=$NB
  [[ -z $prog || $DATA == *" $prog "* ]] && return 0
  if [[ $RUNNERS == *" $prog "* ]]; then             # it runs the string it's given: look inside
    for x in "${words[@]:k+1}"; do
      hard_text_q "$x" && { ask "\`$prog\` is given a command that may reach the SCC"; return 0; }
    done
    return 0
  fi
  if [[ $prog == xargs || $prog == parallel ]]; then  # (check_words follows what they run: grep's
    fed_cmd "$prog" "$(( k + 1 ))"; norm_base "${words[FEDK]:-}"   # arguments are data to the
    [[ $DATA == *" $NB "* ]] && newer=0                              # checks added in 1.3.2)
  fi
  for (( k = k + 1; k < ${#words[@]}; k++ )); do
    (( ${wq[k]:-0} )) && continue                    # quoted text is data
    raw=${words[k]}
    x=${raw##*/}; x=${x##*\\}; [[ $x == *[A-Z]* ]] && { to_lower "$x"; x=$LOW; }; x=${x%.exe}
    if [[ $HARD == *" $x "* ]]; then ask "\`$x\` is an argument of \`$prog\`, which the guard doesn't follow"; return 0; fi
    if (( newer )) && [[ $x == xargs || $x == parallel ]]; then fed_cmd "$x" "$(( k + 1 ))"; fed=$FEDK; fi
    if [[ $SCC_NAMES == *" $x "* ]]; then
      nxt=${words[k+1]:-}
      # each list on its own: joined, they meet in a double space that an empty word matched
      if [[ -n $nxt && ( $SCC_REMOTE == *" $nxt "* || $SCC_SETUP == *" $nxt "* ) ]] \
         || [[ $nxt == config && ( ${words[k+2]:-} == set || ${words[k+2]:-} == edit ) ]]; then
        ask "\`scc $nxt\` is an argument of \`$prog\`"; return 0
      fi
      # scc as a command (a bare name, .../bin/scc, -m scc_kit), not a folder (src/scc_kit)
      if (( newer )) && [[ ( $raw != */* && $raw != *\\* ) || $raw == */bin/* || $raw == *\\bin\\* || ${words[k-1]} == -m ]]; then
        (( k == fed )) && { ask "\`$x\` is run by xargs or parallel, which add words from their input"; return 0; }
        # shellcheck disable=SC2053  # $RUN_TIME is a pattern
        if (( ! ${wq[k+1]:-0} )) && [[ $nxt == $RUN_TIME_ARG || $nxt == :::* ]]; then   # (tar c scc *.log: files)
          ask "\`scc $nxt\` is filled in when the command runs"; return 0
        fi
      fi
    fi
  done
  return 0
}

fed_cmd() { # PROG K: FEDK, the index in words[] of the command xargs or parallel (PROG) runs,
  # past its options from K
  local k=$2
  while (( k < ${#words[@]} )) && [[ ${words[k]} == -* ]]; do
    takes_value "$1" "${words[k]}" && (( k++ ))
    (( k++ ))
  done
  FEDK=$k
}

paren_end() { # I: PEND, the index of the ')' that closes the '(' at I in the caller's s (or
  # its end). No subshell, and s isn't copied: both were slow for many $(( )). The second reading
  # counts quotes ('', "", $'', ``) and \ as bash does: ((a ")") ) is two subshells, not
  # arithmetic; the first reads as 1.3.1 did, so the stricter of the two stands.
  local i=$1 n=${#s} level=0 chunk="" cb=-1 q="" ch run=$RUN_PARQ
  (( SPLIT )) && run=$RUN_PAREN
  if (( SCAN_LEFT <= 0 )); then OVER=1; PEND=$(( n - 1 )); return 0; fi
  for (( ; i < n; i++ )); do
    if (( cb < 0 || i >= cb + 4088 )); then cb=$i; chunk=${s:i:4096}; fi
    ch=${chunk:i-cb:1}
    if [[ -n $q ]]; then                               # (a: $'...', where \' doesn't end it)
      if [[ $q == "'" && ${chunk:i-cb:256} =~ $RUN_SQ ]]; then (( i += ${#BASH_REMATCH[0]} - 1 ))
      elif [[ $q != "'" && $ch == \\ ]]; then (( i++ ))
      elif [[ $ch == "$q" || ( $q == a && $ch == "'" ) ]]; then q=""; fi
      continue
    fi
    # (the first reading's run takes all but ( and ): quotes don't count there, as in 1.3.1)
    if [[ ${chunk:i-cb:256} =~ $run ]]; then (( i += ${#BASH_REMATCH[0]} - 1 )); continue; fi
    case $ch in
      \\) (( i++ ));;
      "'"|'"'|'`') q=$ch;;
      '$') case ${chunk:i-cb+1:1} in '$') (( i++ ));; "'") q=a; (( i++ ));; esac;;   # ($$ is the PID)
      '(') (( level++ ));;
      ')') (( level-- )); if (( level == 0 )); then PEND=$i; (( SCAN_LEFT -= i - $1 )); return 0; fi;;
    esac
  done
  PEND=$(( n - 1 )); (( SCAN_LEFT -= n - $1 ))
}

arith_odd() { # I: after paren_end found arithmetic from I to PEND (the second reading): ask if it
  # holds a quote that moves its end (bash counts quotes there, 1.3.1 didn't), a comment, or a
  # here-document, none of which the guard follows inside (( )) as bash does. PEND is kept.
  (( SPLIT )) && return 0
  local a=${s:$1:PEND-$1+1} e=$PEND
  if [[ $a == *[\'\"\`]* ]]; then
    SPLIT=1; paren_end "$1"; SPLIT=0
    (( PEND == e )) || ask "it has quotes inside (( )) that change where it ends"
    PEND=$e
  fi
  if [[ $a =~ $ARITH_CMT || ( $a == *'<<'* && $a == *$'\n'* ) ]]; then
    ask "it has a comment or a here-document inside (( )), which the guard can't follow there"
  fi
  return 0
}

brace_end() { # I: PEND, the index of the } or ] that closes the ${ or $[ at I in the caller's s
  # (quote-aware, nested; BRACE_OK=0: never closed, PEND then s's end). Reads the caller's window.
  local i=$(( $1 + 1 )) n=${#s} o ch level=0 q=""
  BRACE_OK=0
  if (( SCAN_LEFT <= 0 )); then OVER=1; PEND=$(( n - 1 )); return 0; fi
  o=${chunk:i-cb:1}                                     # (the budget pays for what it reads)
  for (( ; i < n; i++ )); do
    if (( i < cb || i >= cb + 4088 )); then cb=$i; chunk=${s:i:4096}; fi
    ch=${chunk:i-cb:1}
    if [[ -n $q ]]; then
      if [[ $q == '"' && $ch == \\ ]]; then (( i++ )); elif [[ $ch == "$q" ]]; then q=""; fi
      continue
    fi
    case $ch in
      \\) (( i++ ));;
      "'"|'"') q=$ch;;
      '{'|'[') [[ $ch == "$o" ]] && (( level++ ));;
      '}'|']') if [[ ( $o == '{' && $ch == '}' ) || ( $o == '[' && $ch == ']' ) ]]; then
                 (( level-- ))
                 if (( level == 0 )); then PEND=$i; BRACE_OK=1; (( SCAN_LEFT -= i - $1 + 1 )); return 0; fi
               fi;;
    esac
  done
  PEND=$(( n - 1 )); (( SCAN_LEFT -= n - $1 ))
}

parse() { # DEPTH LINE : split a shell command line into simple commands, honouring quotes,
  # comments, line continuations, arithmetic and here-documents
  local depth=$1 s=$2 redir=0 fed_in=$FED            # (fed_in: xargs or parallel runs this, as
  local pin=0 pbar=0 pdone=0 pshell=0 dpend=0          # bash -c '...' after them; pin: after a |;
  local -a words=() wq=() docs=()                      # pbar: its index; pdone: the pipeline's text
  if (( depth > 6 )); then ask "it nests commands too deeply to follow"; return 0; fi   # read up to;
  if [[ $s != *[!A-Za-z0-9\ ./_=:,+%@-]* ]]; then          # pshell: a shell reads the pipe; docs:
    # shellcheck disable=SC2206  # no quotes, globs, tildes or expansions to split wrongly
    words=($s); simple "$depth"; return 0                  # here-documents, whose reader is known
  fi                                                       # from dpend on. Plain words (date, git
  local n=${#2} i c q="" word="" have=0 wquote=0 bt=0 j d unclosed=0   # rev-parse HEAD): split at once.
  local chunk="" cb=-1             # ${s:i:1} measures all of s each time: read from a 4 KB window
  local -a subs=()
  for (( i = 0; i < n; i++ )); do
    if (( cb < 0 || i < cb || i >= cb + 4088 )); then cb=$i; chunk=${s:i:4096}; fi   # (8 to look ahead)
    c=${chunk:i-cb:1}
    if [[ -n $q ]]; then                                   # inside quotes
      if [[ $c == "$q" ]]; then q=""
      elif [[ $q == '"' && $c == \\ ]]; then
        (( i++ )); d=${s:i:1}
        if [[ $d == $'\n' ]]; then :                       # \<newline> joins lines (review C2-1)
        elif [[ $d == [\$\`\"\\] ]]; then word+=$d         # the escapes in "...": \$ \` \" \\;
        else word+=\\$d; fi                                # else the \ stays: "C:\Windows\...\ssh.exe"
      elif [[ $q == '"' && $c == '$' && ${chunk:i-cb+1:2} == '((' ]]; then
        paren_end "$(( i + 2 ))"                           # "$(( arithmetic ))", or "$( (a) )"
        if [[ ${s:PEND+1:1} == ')' ]]; then                # (the end first: scan_subs sets PEND too)
          arith_odd "$(( i + 2 ))"; j=$(( PEND + 1 )); word+=${s:i:j-i+1}; scan_subs "$(( depth + 1 ))" "${s:i:j-i+1}"; i=$j
        else quoted_sub; fi
      elif [[ $q == '"' && ( $c == '`' || ( $c == '$' && ${chunk:i-cb+1:1} == '(' ) ) ]]; then
        quoted_sub                                         # $(...) and `...` run inside "..." too
      else                                                 # (a run of plain text at once)
        if [[ $q == '"' ]]; then d=$RUN_DQ; else d=$RUN_SQ; fi
        if [[ ${chunk:i-cb:256} =~ $d ]]; then word+=${BASH_REMATCH[0]}; (( i += ${#BASH_REMATCH[0]} - 1 ))
        else word+=$c; fi
      fi
      continue
    fi
    if [[ $c == '<' && ${chunk:i-cb+1:2} == '<<' ]]; then  # a here-string: the program's input
      push
      if reads_code; then                                  # its line's text: the command it runs
        d=${s:i+3}; d=${d%%$'\n'*}                         # (bash <<< 'SSH scc qstat')
        hard_text_q "$d"; ask "a shell reads its commands from a here-string"
      fi
      (( i += 2 )); redir=1; continue                      # (its word is no argument)
    fi
    if [[ $c == '<' && ${chunk:i-cb+1:1} == '<' ]]; then   # a here-document: note its delimiter and
      push                                                 # whether it's quoted; who reads it: at the
      doc_mark                                             # command's end (doc_reader)
      d='?'; (( ${#words[@]} )) && { d=0; reads_code && d=$RC_KIND; }   # (as 1.3.1 saw it: bash <<EOF -c ...)
      [[ -n $DOC_DELIM ]] && docs+=("$DOC_DASH$d$DOC_QUOTED$DOC_DELIM")
      continue
    fi
    if [[ $c == $'\n' && ${#docs[@]} -gt 0 ]]; then       # the bodies start on the next line
      push; simple "$depth"
      for d in "${docs[@]}"; do
        doc_body "${d:0:1}" "${d:3}"
        if [[ ${d:1:1} == 1 ]]; then                       # a shell reads it: its text runs (C2-4)
          parse "$(( depth + 1 ))" "$DOC_BODY"
        else                                               # anything else: data. But cmd or
          if [[ ${d:1:1} == 2 ]] || (( pshell )); then     # PowerShell reads it, or a pipe takes
            hard_text "$DOC_BODY" && ask "a shell reads its commands from a here-document"   # it on
          fi                                               # to a shell: the tripwire; and in an
          [[ ${d:2:1} == 0 ]] && scan_subs "$(( depth + 1 ))" "$DOC_BODY"   # unquoted one $( ) runs
        fi
      done
      docs=(); dpend=0; pin=0; pshell=0; pdone=$(( i + 1 ))
      continue
    fi
    case $c in
      "'"|'"') q=$c; have=1; wquote=1;;
      \\)
        (( i++ ))
        if [[ ${s:i:1} != $'\n' ]]; then word+=${s:i:1}; have=1; fi;;   # \<newline>: a continuation
      '#')
        if (( have )); then word+=$c                       # part of a word: a#b
        else                                               # a comment, to the end of the line (C2-2)
          d=${s:i}; d=${d%%$'\n'*}
          (( i += ${#d} - 1 ))
        fi;;
      ' '|$'\t'|$'\r')
        push;;
      '(')
        push
        # (( arithmetic )): data, but a $( ) in it runs. As in bash, only if the inner ( closes
        # with )): ((a) ) is two subshells
        if [[ ${chunk:i-cb+1:1} == '(' && ${#words[@]} -eq 0 ]]; then
          paren_end "$(( i + 1 ))"
          if [[ ${s:PEND+1:1} == ')' ]]; then
            arith_odd "$(( i + 1 ))"; j=$(( PEND + 1 )); scan_subs "$(( depth + 1 ))" "${s:i:j-i+1}"; i=$j; continue   # (scan_subs sets PEND)
          fi
        fi
        simple "$depth";;
      ';'|'&'|'|'|$'\n'|')')                               # ({ } group commands only as words)
        push; simple "$depth"
        (( TIMEUP )) && break
        if [[ $c == '|' && ${chunk:i-cb+1:1} != '|' ]]; then   # | or |&: the next command reads a pipe
          pin=1; pbar=$i
          [[ ${chunk:i-cb+1:1} == '&' ]] && (( i++ ))
        else
          [[ $c == '|' ]] && (( i++ ))                     # ||
          pin=0
          [[ $c == ')' ]] || pdone=$(( i + 1 ))            # a new pipeline (a ( ) group: still in it)
          [[ $c == $'\n' ]] && pshell=0
        fi;;
      '<'|'>')
        if [[ ${chunk:i-cb+1:1} == '(' ]]; then            # <(cmd), >(cmd): commands. A shell reading
          push                                             # <(...) runs what it prints (bash < <(...)):
          if [[ $c == '<' ]] && reads_code; then           # the tripwire over its text
            paren_end "$(( i + 1 ))"
            hard_text "${s:i:PEND-i+1}" && ask "a shell reads its commands from a process substitution"
          fi
          simple "$depth"; continue
        fi
        # a redirection: a bare number just before it is its descriptor (2>), and the next word
        # its target, a file rather than a command (review C2-4)
        if (( have )) && [[ $word =~ ^[0-9]+$ ]]; then word=""; have=0; wquote=0; fi
        push
        while [[ ${s:i+1:1} == [\>\&\|] ]]; do (( i++ )); done          # >> >& >| <&
        redir=1;;
      '`')
        if (( SPLIT )); then                               # as before 1.3.2: a command ends here
          push
          (( ${#words[@]} )) || [[ ${s:0:i} == *'`'* ]] || ask "its command name is made at run time"
          simple "$depth"
        else run_time_part; fi;;
      '$')
        j=-1                                               # $(( arithmetic )): part of a word, but
        if [[ ${chunk:i-cb+1:2} == '((' ]]; then           # a $( ) in it runs. As in bash, only if
          paren_end "$(( i + 2 ))"                         # the inner ( closes with )): $((a) ) is
          [[ ${s:PEND+1:1} == ')' ]] && { arith_odd "$(( i + 2 ))"; j=$(( PEND + 1 )); }   # $( (a) )
        fi
        if (( ! SPLIT && j < 0 )) && [[ ${chunk:i-cb+1:1} == '$' ]]; then   # $$: the PID ($$'...' is a
          word+='$$'; have=1; (( i++ )); continue                               # plain '...' after it)
        fi
        if (( ! SPLIT && j < 0 )) && [[ ${chunk:i-cb+1:1} == "'" ]]; then    # $'...': ANSI-C quoting, where \'
          if [[ ${chunk:i-cb:256} =~ $ANSI_STR || ${s:i} =~ $ANSI_STR ]]; then   # doesn't end it
            j=$(( i + ${#BASH_REMATCH[0]} - 1 )); word+=${s:i:j-i+1}; have=1; i=$j; continue
          fi
          ask "it has an unclosed \$'"; word+=${s:i}; have=1; i=$(( ${#s} - 1 )); continue
        fi
        if (( ! SPLIT && j < 0 )) && [[ ${chunk:i-cb+1:1} == [\{\[] ]]; then   # ${...} or $[...]: one
          brace_end "$i"; j=$PEND                         # unit, its $( ) run (a << in it is no
          (( BRACE_OK )) || ask "it has an unclosed \${ or \$["   # here-document)
        fi
        if (( j >= 0 )); then
          word+=${s:i:j-i+1}; have=1
          scan_subs "$(( depth + 1 ))" "${s:i:j-i+1}"; i=$j
        elif [[ ${chunk:i-cb+1:1} == '(' ]]; then
          if (( SPLIT )); then                             # as before 1.3.2: a command ends here
            push
            (( ${#words[@]} )) || ask "its command name is made at run time"
            simple "$depth"; (( i++ ))
          else run_time_part; fi
        else word+=$c; have=1; fi;;
      *) if [[ ${chunk:i-cb:256} =~ $RUN_WORD ]]; then word+=${BASH_REMATCH[0]}; (( i += ${#BASH_REMATCH[0]} - 1 ))
         else word+=$c; fi
         have=1;;
    esac
  done
  push
  [[ -n $q ]] && ask "it has an unclosed quote"
  simple "$depth"
  local sub SEEN=$'\x1f'
  for sub in "${subs[@]}"; do
    (( TIMEUP )) && break
    once "$sub" && parse "$(( depth + 1 ))" "$sub"
  done
  return 0
}

once() { # BODY: is this substitution's command new to the caller's SEEN? (One read twice decides
  # the same; 4 KB of them are remembered. \x1f can't be in a command: JSON's \u001f is a space.)
  [[ $1 == *$'\x1f'* ]] && return 0
  [[ $SEEN == *$'\x1f'"$1"$'\x1f'* ]] && return 1
  (( ${#SEEN} < 4096 )) && SEEN+=$1$'\x1f'
  return 0
}

run_time_part() { # parse's $( or ` at i: the substitution is part of the current word, with its
  # text (filled in when the command runs: RUN_TIME sees its $ or `), and its command is checked
  # on its own. Uses parse's s, i, word, have and subs.
  sub_scan "$i"
  (( SUB_OK )) || ask "it has an unclosed \$( or \`, or one whose end the guard can't be sure of"
  sub_body_once
  word+=${s:i:SUB_END-i+1}; have=1; i=$SUB_END
}

sub_body_once() { # parse's subs gets SUB_BODY, unless it's an unclosed one after the first in this
  # parse: bash runs nothing after an unclosed $(, and each later body is part of the first
  # (read them all, and each in turn reads the rest again: exponential)
  if (( ! SUB_CLOSED )); then (( unclosed )) && return 0; unclosed=1; fi
  subs+=("$SUB_BODY")
}

quoted_sub() { # parse's $( or ` at i, inside "...": its command is checked on its own. Split (as
  # before 1.3.2): an unclosed one's text stays in the word, read on to the closing quote; a
  # closed one is passed over, as its body is read: read on, a quoted here-document's text in it
  # was taken for commands ("$(cat <<'EOF' ... `scc submit` ... EOF)", Claude Code's commits).
  # Else as unquoted.
  if (( SPLIT )); then
    if [[ $c == '`' ]]; then
      bt=$(( !bt ))
      if (( ! bt )); then word+=$c; return 0; fi          # the closing one (of an unclosed pair)
    fi
    sub_scan "$i"
    (( SUB_OK )) || ask "it has an unclosed \$( or \`, or one whose end the guard can't be sure of"
    sub_body_once
    if (( SUB_CLOSED )); then
      [[ $c == '`' ]] && bt=0
      word+=${s:i:SUB_END-i+1}; i=$SUB_END
    else word+=$c; fi
  else
    run_time_part
  fi
}

sub_scan() { # I: the substitution at I in the caller's s ($( or `): sets SUB_BODY (its command),
  # SUB_END (the index of its close, or of s's end) and SUB_OK (0: no close, or one the guard
  # can't be sure of: a case statement, or a ) in a comment). Follows quotes, nested
  # substitutions, ${...} and here-documents; s isn't copied, no subshell (Git Bash forks
  # slowly), and s is read through the caller's 4 KB window (chunk, cb), which holds I. The
  # stack stk: c in $( ), p in ( ), v in ${ }, d in "...", s in '...', a in $'...', b in `...`.
  local i=$1 n=${#s} c top stk start sure=1 bq=0 d
  local -a hd=()
  if [[ ${chunk:i-cb:1} == '`' ]]; then stk=b; bq=1; start=$(( i + 1 )); else stk=c; start=$(( i + 2 )); fi
  if (( SCAN_LEFT <= 0 )); then                        # out of time: as unclosed (OVER: blocked)
    OVER=1; SUB_END=$(( n - 1 )); SUB_BODY=""; SUB_OK=0; SUB_CLOSED=1; return 0
  fi
  for (( i = start; i < n; i++ )); do
    if (( cb < 0 || i < cb || i >= cb + 4088 )); then cb=$i; chunk=${s:i:4096}; fi
    c=${chunk:i-cb:1}
    top=${stk:${#stk}-1:1}
    case $top in
      b) d=$RUN_BQ;; s) d=$RUN_SQ;; a) d=$RUN_ANSI;; d) d=$RUN_DQ;; v) d=$RUN_VAR;; m) d=$RUN_PAREN;; r) d=$RUN_BRK;; *) d=$RUN_CMD;;
    esac
    if [[ ${chunk:i-cb:256} =~ $d ]]; then                   # characters that change nothing: at once
      d=${BASH_REMATCH[0]}
      if [[ $top == [cp] && $d == case && ${chunk:i-cb+4:1} == [[:space:]] ]] \
         && [[ $i == "$start" || ${s:i-1:1} == [[:space:]\;\&\|\(\)] ]]; then
        sure=0                                             # a case statement: its patterns end in )
      fi
      (( i += ${#d} - 1 )); continue
    fi
    case $top in
      b) case $c in \\) (( i++ ));; '`') stk=${stk%?};; esac;;
      s) [[ $c == "'" ]] && stk=${stk%?};;
      a) case $c in \\) (( i++ ));; "'") stk=${stk%?};; esac;;
      m) case $c in '(') stk+=m;; ')') stk=${stk%?};; esac;;   # arithmetic: a << in it is a shift
      r) case $c in '[') stk+=r;; ']') stk=${stk%?};; esac;;   # $[ ]: the same
      d) case $c in
           \\) (( i++ ));;
           '"') stk=${stk%?};;
           '`') stk+=b;;
           '$') if [[ ${chunk:i-cb+1:2} == '((' ]]; then stk+=mm; (( i += 2 ))
                else case ${chunk:i-cb+1:1} in '(') stk+=c; (( i++ ));; '{') stk+=v; (( i++ ));; '[') stk+=r; (( i++ ));; esac; fi;;
         esac;;
      *) case $c in                                        # a command (c, p), or ${ } (v)
           "'") stk+=s;;
           '"') stk+=d;;
           '`') stk+=b;;
           \\) (( i++ ));;
           '$') if [[ ${chunk:i-cb+1:2} == '((' ]]; then stk+=mm; (( i += 2 ))   # $(( )): two to close
                else case ${chunk:i-cb+1:1} in
                       '(') stk+=c; (( i++ ));;
                       '{') stk+=v; (( i++ ));;
                       '[') stk+=r; (( i++ ));;
                       "'") stk+=a; (( i++ ));;
                       '$') (( i++ ));;                    # $$, the PID: $$'...' is a plain '...'
                     esac
                fi;;
           '(') if [[ $top != v && ${chunk:i-cb+1:1} == '(' ]]; then stk+=mm; (( i++ ))   # (( arithmetic ))
                elif [[ $top != v ]]; then stk+=p; fi;;
           ')') [[ $top == v ]] || stk=${stk%?};;
           '}') [[ $top == v ]] && stk=${stk%?};;
           '#') if [[ $top != v && ( $i == "$start" || ( ${s:i-1:1} == [[:space:]\;\&\|\(\)] && ${s:i-2:1} != \\ ) ) ]]; then   # (x\ # : no comment)
                  d=${s:i}; d=${d%%$'\n'*}                 # a comment: bash versions differ on a )
                  [[ $d == *')'* ]] && sure=0              # in it
                  (( i += ${#d} - 1 ))
                fi;;
           '<') if [[ $top != v && ${chunk:i-cb+1:1} == '<' ]]; then
                  if [[ ${chunk:i-cb+2:1} == '<' ]]; then (( i += 2 ))        # <<<: a here-string
                  else doc_mark; [[ -n $DOC_DELIM ]] && hd+=("$DOC_DASH$DOC_DELIM"); fi
                fi;;
           $'\n') if (( ${#hd[@]} )); then                 # here-document bodies: skipped
                    for d in "${hd[@]}"; do doc_body "${d:0:1}" "${d:1}"; done
                    hd=()
                  fi;;
         esac;;
    esac
    [[ -z $stk ]] && break
  done
  if [[ -z $stk ]]; then SUB_END=$i; SUB_BODY=${s:start:i-start}; SUB_OK=$sure; SUB_CLOSED=1
  else SUB_END=$(( n - 1 )); SUB_BODY=${s:start}; SUB_OK=0; SUB_CLOSED=0; fi
  (( SCAN_LEFT -= SUB_END - start ))
  if (( bq )) && [[ $SUB_BODY == *\\* ]]; then           # in ` `, \\ \` and \$ are escapes
    SUB_BODY=${SUB_BODY//\\\\/$'\001'}; SUB_BODY=${SUB_BODY//\\\`/\`}
    SUB_BODY=${SUB_BODY//\\\$/\$}; SUB_BODY=${SUB_BODY//$'\001'/\\}
  fi
  return 0
}

doc_mark() { # at i in the caller's s, a here-document's <<: DOC_DELIM (quotes removed),
  # DOC_DASH (1: <<-), DOC_QUOTED (1: no expansions in the body); i moves to its last character
  local j=$(( i + 2 ))
  DOC_DASH=0; DOC_QUOTED=0; DOC_DELIM=""
  [[ ${s:j:1} == '-' ]] && { DOC_DASH=1; (( j++ )); }
  while [[ ${s:j:1} == ' ' || ${s:j:1} == $'\t' ]]; do (( j++ )); done
  while (( j < n )) && [[ ${s:j:1} != [[:space:]\;\&\|\<\>\(\)] ]]; do
    if [[ ${s:j:1} == [\'\"\\] ]]; then DOC_QUOTED=1; else DOC_DELIM+=${s:j:1}; fi
    (( j++ ))
  done
  i=$(( j - 1 ))
}

doc_body() { # DASH DELIM: the here-document whose body starts after the newline at i in the
  # caller's s: DOC_BODY; i moves to the newline after its delimiter line (or past s's end)
  local dl=$2 rest pre line
  if [[ $1 == 0 ]]; then                                 # <<: the body ends at a line DELIM
    rest=${s:i+1}$'\n'
    if [[ $rest == "$dl"$'\n'* ]]; then DOC_BODY=""; i=$(( i + 1 + ${#dl} ))
    else
      pre=${rest%%$'\n'"$dl"$'\n'*}
      if [[ $pre == "$rest" ]]; then DOC_BODY=${s:i+1}; i=$n          # never ends: all body
      else DOC_BODY=$pre; i=$(( i + 1 + ${#pre} + 1 + ${#dl} )); fi
    fi
  else                                                   # <<-: leading tabs don't count. Line by
    DOC_BODY=""; rest=${s:i+1}                           # line from a copy: ${s:j:1} for each
    while (( i + 1 < n )); do                            # character measured all of s each time
      line=${rest%%$'\n'*}
      (( i += ${#line} + 1 ))
      [[ ${line#"${line%%[!$'\t']*}"} == "$dl" ]] && break
      DOC_BODY+=$line$'\n'
      [[ $line == "$rest" ]] && break                    # the last line
      rest=${rest#*$'\n'}
    done
  fi
}

scan_subs() { # DEPTH TEXT: the commands in TEXT's $( ) and ` `, which run where the rest is data
  # (an unquoted here-document's body; arithmetic)
  local depth=$1 s=$2 n=${#2} i c chunk="" cb=-1 end body SEEN=$'\x1f' unclosed=0
  [[ $s == *\$\(* || $s == *\`* ]] || return 0
  for (( i = 0; i < n; i++ )); do
    if (( cb < 0 || i >= cb + 4088 )); then cb=$i; chunk=${s:i:4096}; fi
    if [[ ${chunk:i-cb:256} =~ $RUN_SUBS ]]; then (( i += ${#BASH_REMATCH[0]} - 1 )); continue; fi   # (at once)
    c=${chunk:i-cb:1}
    if [[ $c == \\ ]]; then (( i++ )); continue; fi
    if [[ $c == '$' && ${chunk:i-cb+1:2} == '((' ]]; then  # arithmetic (read on: a $( ) in it), unless
      paren_end "$(( i + 2 ))"                             # its inner ( closes alone: $( (a) )
      [[ ${s:PEND+1:1} == ')' ]] && { arith_odd "$(( i + 2 ))"; continue; }
    elif ! [[ $c == '`' || ( $c == '$' && ${chunk:i-cb+1:1} == '(' ) ]]; then continue; fi
    sub_scan "$i"
    (( SUB_OK )) || ask "it has an unclosed \$( or \`, or one whose end the guard can't be sure of"
    end=$SUB_END; body=$SUB_BODY
    if (( ! SUB_CLOSED )); then (( unclosed )) && break; unclosed=1; fi   # (as sub_body_once)
    once "$body" && parse "$depth" "$body"
    i=$end
  done
}

json_command() { # CMD: the "command" string of the hook's JSON input, unescaped. Set, not printed:
  # Git Bash takes the carriage returns out of a $( )'s output, and they matter (PowerShell)
  local input=$1 re='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"' s
  [[ $input =~ $re ]] || return 1
  s=${BASH_REMATCH[1]}
  [[ $s == *\\* ]] || { CMD=$s; return 0; }
  if (( BASH_VERSINFO[0] < 4 )) && command -v awk > /dev/null 2>&1; then
    # bash 3.2 (macOS's /bin/bash) does ${s//a/b} in time quadratic in the matches: a 64 KB
    # command took over 30 s, the hook's whole time. awk makes the same replacements, in the
    # same order, in linear time. (The \001 goes back as "\\", one backslash in every awk. The
    # x keeps trailing newlines through the $( ).)
    CMD=$(printf '%s' "$s" | LC_ALL=C awk '
      NR > 1 { printf "\n" }
      { gsub(/\\\\/, "\001"); gsub(/\\n/, "\n"); gsub(/\\t/, "\t"); gsub(/\\r/, "\r")
        gsub(/\\"/, "\""); gsub(/\\\//, "/"); gsub(/\\b/, " "); gsub(/\\f/, " ")
        gsub(/\\u[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]/, " ")
        gsub(/\001/, "\\"); printf "%s", $0 } END { printf "x" }') || return 1   # awk failed: unreadable, blocked
    CMD=${CMD%x}
    return 0
  fi
  s=${s//\\\\/$'\001'}                                   # whole-string replacements: fast in bash 4+
  s=${s//\\n/$'\n'}; s=${s//\\t/$'\t'}; s=${s//\\r/$'\r'}
  s=${s//\\\"/\"}; s=${s//\\\//\/}; s=${s//\\b/ }; s=${s//\\f/ }
  while [[ $s =~ \\u[0-9a-fA-F]{4} ]]; do s=${s//"${BASH_REMATCH[0]}"/ }; done   # a control character
  s=${s//$'\001'/\\}
  CMD=$s
}

json_str() { # TEXT -> a JSON string body
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}; s=${s//$'\n'/ }; s=${s//$'\t'/ }; s=${s//$'\r'/ }
  printf '%s' "$s"
}

input=$(cat)
tool_re='"tool_name"[[:space:]]*:[[:space:]]*"([^"]*)"'
if [[ $input =~ $tool_re ]]; then tool=${BASH_REMATCH[1]}; else tool=""; fi
[[ -z $tool || $tool == Bash || $tool == PowerShell ]] || exit 0    # other tools: not this guard's
# Fail closed: a command that can't be read is blocked, not waved through (C2-6)
json_command "$input" || block "(unreadable)" "couldn't be read by the guard (unexpected hook input), so it was stopped to be safe"
cmd=$CMD
read_all() { # TEXT: read as 1.3.1 did (commands split where a substitution starts and ends); and,
  # with a $( ), ` `, ${ } or $[ ] in it and time to spare (the hook has 30 s, and each step is
  # slow under Git Bash), with each substitution part of its word. A block from either stands, then
  # an ask from either; so nothing reads weaker than 1.3.1, and a close misread in one reading
  # leaves no command unread.
  # (SCAN_LEFT: the characters paren_end, sub_scan and brace_end may scan in a reading; past it,
  # what they're asked for counts as unclosed, and the command is blocked: OVER)
  SPLIT=1; FED=0; SCAN_LEFT=$(( 4 * ${#1} + 32768 )); parse 0 "$1"; SPLIT=0
  if [[ $1 == *\$[\(\{\[\']* || $1 == *\`* || $1 == *'(('* ]]; then   # (( and $'': read as bash does
    if (( SECONDS < 8 && ! TIMEUP )); then
      FED=0; SCAN_LEFT=$(( 4 * ${#1} + 32768 )); parse 0 "$1"
    elif (( ! TIMEUP )); then                    # (only that reading takes ${ } as one unit)
      ask_hard "it's too long to read both ways in time"
    fi
  fi
}

STRICT=0; guard_strict && STRICT=1
lf=$cmd; [[ $cmd == *$'\r'* ]] && lf=${cmd//$'\r'/$'\n'}   # (for the text checks: PowerShell ends a
                                                         # statement at a carriage return)
if (( STRICT )); then                                    # strict: a command naming the guard's own
  t=$lf                                                  # settings asks, at any length
  (( ${#t} <= MAX_PARSE )) && { t=${t//\\//}; t=${t//[\"\']/}; }   # (C:\...\.config\scc, gu''ard)
  if [[ $t == *[Gg][Uu][Aa][Rr][Dd][-?*[][Ss?*[][Tt?*[]* || $t == *GUARD_STRICT* || $t == *[/~].[Cc][*?[]* \
        || $t == *.[Cc][Oo][Nn][Ff][Ii][Gg]/[Ss*?[][Cc*?[][Cc*?[]* \
        || ( $t == *.claude/settings* && ( $t == *'>'* || $t =~ (^|[[:space:];&|])(tee|mv|cp|rm|sed|perl|python3?|node|ln|truncate|dd|install)([[:space:]]|$) ) ) ]]; then
    # (guard-strict, guard?strict, SCC_GUARD_STRICT; ~/.config/scc, sc[c], s?c, ~/.c*/scc,
    # ~/.c?nfig; Claude Code's settings, whose env could move what the hook reads; not
    # scc-guard.sh, guard_strict, ls *.c*, ~/.config/Code or a folder named SCC)
    ask "it names the guard's own settings, which only you change (scc config set --user guard.strict)"
  fi
fi
if [[ $tool == PowerShell ]]; then                       # not sh syntax: the tripwire over its text (C2-8),
  # and over it without quotes or backticks (PowerShell's escape): wsl scc 'sub'mit, s`sh
  { named "$lf" || hard_text_q "$lf"; } && ask "this PowerShell command names a command that reaches the SCC"
  if [[ $lf =~ $PS_ENCODED_RE ]]; then ask_hard "PowerShell is given an encoded command, which the guard can't read"; fi
elif (( ${#cmd} > MAX_PARSE )); then                     # too long to parse in time: tripwire only
  hard_text "$lf" && ask "it is too long to check in full and names a command that reaches the SCC"
else
  SECONDS=0
  text=$cmd; [[ $cmd == *$'\r'* ]] && text=${cmd//$'\r'/}   # Git Bash ignores a CR (EOF<CR> ends a here-document)
  read_all "$text"
  if [[ $text == *\\$'\n'* ]]; then                          # line continuations joined everywhere, in
    if (( SECONDS < 8 )); then read_all "${text//\\$'\n'/}"   # "$( )" too: "$(ca\<newline>se ...)"
    elif (( ! TIMEUP )); then ask_hard "it's too long to read both ways in time"; fi
  fi
  if [[ $cmd == *$'\r'* ]]; then                             # bash on Linux and macOS: a CR is part
    if (( SECONDS < 8 )); then read_all "${cmd//$'\r'/$'\x1e'}"   # of a word (echo x \r# ; ssh ...).
    elif (( ! TIMEUP )); then ask_hard "it's too long to read both ways in time"; fi
  fi                                                        # As \x1e, which Git Bash keeps in arrays
                                                            # (not CRs), and JSON can't hold (\u001e
                                                            # is a space)
  (( OVER )) && block "(too nested)" "has more nested or unclosed parts than the guard can read in time, so it was stopped to be safe: split it into shorter commands"
  if (( TIMEUP )); then                                     # 20 s in (a slow machine, a dense
    block "(too long)" "couldn't be checked in full in time (the hook has 30 s), so it was stopped to be safe, as a timed-out hook stops it: split it into shorter commands"
  fi                                                        # command): stopped, as a timeout would
fi
# Relaxed (the default; guard.strict false): ask only about a command whose text names one that
# reaches the SCC, or one the guard can't read at all. What the guard merely can't tell is left
# to Claude Code's permission rules.
[[ -z $ASK ]] || (( STRICT || HARD_ASK || HARD_HIT )) || named "$lf" || ASK=""
if [[ -n $ASK ]]; then
  reason="The SCC kit guard couldn't tell whether this command reaches the SCC: $ASK. Commands that contact the SCC are the user's to run."
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "%s"}}\n' \
    "$(json_str "$reason")"
fi
exit 0
