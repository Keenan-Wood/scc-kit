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
#   set|edit`. However they are spelled: any path (~/.local/bin/scc), launcher (uv run,
#   uv run -m, uvx, python3.x -I -m scc_kit, wsl.exe -e, bash -c '...', a shell reading a
#   here-document, env, timeout, xargs, find -exec ...), options before the subcommand
#   (scc config --user set), line continuations and comments.
# - ask (Claude Code asks the user): it can't tell. An unclosed quote, a command name made at
#   run time ($(which scc) submit), a command string for tmux, screen or su that names one of
#   those commands, or such a name left as an unquoted argument of a program the guard doesn't
#   follow (a tripwire). For the PowerShell tool, whose syntax differs, the tripwire alone.
# - allow (exit 0): the permission rules decide. Quoted text, and here-documents read by
#   anything but a shell, are data: grep -E 'ssh|rsync' and git commit -m "fix ssh" pass.
# It is a guard rail, not a sandbox: code Claude writes can still do anything when it runs
# (see the README's Claude Code section and .claude/skills/scc-jobs/SKILL.md).
export LC_ALL=C                    # byte-wise strings: several times faster (review C2-5)

BLOCKED=" ssh scp sftp sshfs rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls "
BLOCKED+="scc-submit scc-env scc-task scc-lib.sh "                 # single spaces: matched as ' NAME '
HARD=" ssh scp sftp sshfs rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls "
SCC_REMOTE=" submit session queue fetch cancel watch task keepalive cluster _jobs "
SCC_SETUP=" init extension "
JOBS_WRITE=" watch start update acct mark-fetched cancel register "
SHELLS=" bash sh zsh dash ksh "
# programs whose arguments are data (the tripwire leaves them alone)
DATA=" echo printf cat head tail less more grep egrep fgrep rg ag ack sed awk gawk cut sort uniq "
DATA+="wc tr diff cmp comm jq yq ls stat file which type whereis command man help info git test [ "
DATA+="[[ touch mkdir cp mv rm ln chmod tee basename dirname realpath readlink date sleep true "
DATA+="false read cd pushd popd export unset local declare "
# programs that run a command string they are given
RUNNERS=" tmux screen su runuser "
HARD_RE='(^|[^A-Za-z0-9_.-])(ssh|scp|sftp|sshfs|rsync|sshpass|autossh|mosh|qsub|qdel|qalter|qmod|qrsh|qlogin|qhold|qrls|scc-submit|scc-env|scc-task)([^A-Za-z0-9_-]|$)'
HARD_RE+='|(^|[^A-Za-z0-9_.-])(scc|scc-kit|scc_kit)[[:space:]]+(-[^[:space:]]*[[:space:]]+)*'
HARD_RE+='(submit|session|queue|fetch|cancel|watch|task|keepalive|cluster|init|extension)([^A-Za-z0-9_-]|$)'
MAX_PARSE=65536                    # longer commands get only the tripwire over their whole text
if (( BASH_VERSINFO[0] < 4 )); then MAX_PARSE=24576; fi   # bash 3.2 (macOS's /bin/bash) parses slower
ASK=""                             # the first reason to ask; a block wins over it

block() { # WHAT [WHY]
  echo "Blocked by the SCC kit guard (.claude/hooks/scc-guard.sh): \`$1\` ${2:-contacts the SCC or changes the job record}. The user runs these commands themselves (see .claude/skills/scc-jobs/SKILL.md): suggest it to them instead." >&2
  exit 2
}

ask() { [[ -n $ASK ]] || ASK=$1; }

lower() { # TEXT -> ASCII lower case (bash 3.2, macOS's /bin/bash, has no ${x,,})
  local s=$1 out="" c i k U=ABCDEFGHIJKLMNOPQRSTUVWXYZ L=abcdefghijklmnopqrstuvwxyz
  for (( i = 0; i < ${#s}; i++ )); do
    c=${s:i:1}
    if [[ $U == *"$c"* ]]; then k=${U%%"$c"*}; out+=${L:${#k}:1}; else out+=$c; fi
  done
  printf '%s' "$out"
}

hard_text() { [[ $1 =~ $HARD_RE ]]; }    # TEXT names a command that reaches the SCC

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
  return 0
}

check_module() { # python -m MODULE ARGS...
  local mod=$1 w; shift
  case $mod in
    scc_kit|scc_kit.cli|scc_kit.__main__) check_scc "$@";;
    scc_kit.jobs)
      for w in "$@"; do
        [[ $w == -* ]] && continue
        if [[ $w == cancel && " $* " == *" --check "* ]]; then break; fi   # read-only (C2-18)
        [[ -n $w && $JOBS_WRITE == *" $w "* ]] && block "python -m scc_kit.jobs $w"
        break
      done;;
  esac
  return 0
}

takes_value() { # WRAPPER OPTION: does the wrapper's option take the next word as its value?
  case $1:$2 in
    sudo:-u|sudo:-g|sudo:-C|sudo:-p|sudo:-h|sudo:-D|sudo:--user|sudo:--group|doas:-u|doas:-C) return 0;;
    env:-u|env:--unset|env:-C|env:--chdir) return 0;;
    nice:-n|nice:--adjustment|ionice:-c|ionice:-n|ionice:-p|chrt:-p) return 0;;
    timeout:-s|timeout:--signal|timeout:-k|timeout:--kill-after) return 0;;
    stdbuf:-i|stdbuf:-o|stdbuf:-e|taskset:-c|taskset:--cpu-list|watch:-n|watch:--interval) return 0;;
  esac
  return 1
}

check_words() { # DEPTH WORD... : one simple command
  local depth=$1; shift
  local -a w=("$@")
  local n=${#w[@]} i=0 base t
  if (( depth > 6 )); then ask "it nests commands too deeply to follow"; return 0; fi
  while (( i < n )); do
    t=${w[i]}
    base=${t##*/}
    case $base in
      GIT_SSH=*|GIT_SSH_COMMAND=*|RSYNC_RSH=*) block "${t%%=*}=..." "sets a remote shell";;
    esac
    if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then (( i++ )); continue; fi    # VAR=value
    case $base in
      sudo|doas|env|nohup|nice|time|exec|stdbuf|timeout|caffeinate|unbuffer|then|do|else|elif|if|while|until|'!'|'{'|'}'|setsid|ionice|chrt|taskset|coproc)
        (( i++ ))
        while (( i < n )); do
          t=${w[i]}
          if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
            [[ ${t%%=*} == GIT_SSH* || ${t%%=*} == RSYNC_RSH ]] && block "${t%%=*}=..." "sets a remote shell"
            (( i++ )); continue
          fi
          if [[ $base == env && ( $t == -S || $t == --split-string ) ]]; then  # env -S 'cmd args'
            parse "$(( depth + 1 ))" "${w[*]:i+1}"; return 0
          fi
          case $t in
            -*) takes_value "$base" "$t" && (( i++ )); (( i++ ));;
            [0-9]*) if [[ $base =~ ^(timeout|nice|chrt|taskset)$ ]]; then (( i++ )); else break; fi;;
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
            -*c) [[ ${w[k]} =~ ^-[A-Za-z]*c$ ]] && { parse "$(( depth + 1 ))" "${w[k+1]:-}"; return 0; };;
          esac
        done
        return 0;;
      cmd|cmd.exe|CMD.EXE)                            # cmd.exe /c CMD...
        local k
        for (( k = i + 1; k < n; k++ )); do
          if [[ $(lower "${w[k]}") == /[ck] ]]; then parse "$(( depth + 1 ))" "${w[*]:k+1}"; return 0; fi
        done
        return 0;;
      powershell|powershell.exe|pwsh|pwsh.exe)        # powershell -Command 'CMD' (the tripwire: its syntax isn't sh's)
        local k
        for (( k = i + 1; k < n; k++ )); do
          case $(lower "${w[k]}") in
            -c|-command|-commandwithargs) hard_text "${w[*]:k+1}" && ask "PowerShell is given a command that may reach the SCC"; return 0;;
            -e|-ec|-encodedcommand) ask "PowerShell is given an encoded command"; return 0;;
          esac
        done
        return 0;;
      command|builtin)
        [[ ${w[i+1]:-} == -v || ${w[i+1]:-} == -V ]] && return 0    # only looks the name up
        (( i++ )); continue;;
      eval)
        parse "$(( depth + 1 ))" "${w[*]:i+1}"; return 0;;
      xargs|parallel)
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in -I|-n|-P|-L|-d|-E|-s|-a|-j) (( i++ ));; esac
          (( i++ ))
        done
        continue;;
      find)
        local j
        for (( j = i + 1; j < n; j++ )); do
          if [[ ${w[j]} == -exec || ${w[j]} == -execdir || ${w[j]} == -ok || ${w[j]} == -okdir ]]; then
            check_words "$(( depth + 1 ))" "${w[@]:j+1}"; return 0
          fi
        done
        return 0;;
      wsl|wsl.exe)
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in
            -e|--exec|--) (( i++ )); break;;
            -d|--distribution|-u|--user|--cd|--shell-type) (( i += 2 ));;
            *) (( i++ ));;
          esac
        done
        continue;;
      bash|sh|zsh|dash|ksh|bash.exe|sh.exe)
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          [[ ${w[i]} =~ ^-[A-Za-z]*n[A-Za-z]*$ ]] && return 0             # -n: syntax check, runs nothing
          if [[ ${w[i]} =~ ^-[A-Za-z]*c[A-Za-z]*$ ]]; then              # -c, -lc, -ic: a command string
            [[ ${w[i+1]:-} == -- ]] && (( i++ ))
            parse "$(( depth + 1 ))" "${w[i+1]:-}"; return 0
          fi
          [[ ${w[i]} == -o || ${w[i]} == +o || ${w[i]} == -O || ${w[i]} == +O ]] && (( i++ ))
          (( i++ ))
        done
        continue;;                                                     # bash SCRIPT: check its name
      source|.)
        (( i++ )); continue;;
      uv|uv.exe)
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
      uvx|pipx|uvx.exe)
        (( i++ ))
        [[ $base == pipx* && ${w[i]:-} == run ]] && (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in --from|--with|--python|-p|--spec) (( i++ ));; esac
          (( i++ ))
        done
        continue;;
      python|python3|python3.*|python.exe|py|py.exe|pypy|pypy3)    # python3.* covers python3.exe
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
      git|git.exe)                                    # a custom ssh command: -c core.sshCommand=..., git config
        local k sub=""
        for (( k = i + 1; k < n; k++ )); do
          t=${w[k]}
          if [[ $t == -c ]]; then
            [[ ${w[k+1]:-} == *[sS][sS][hH][cC]ommand* ]] && block "git with a custom ssh command" "sets a remote shell"
            (( k++ )); continue
          fi
          [[ $t == -c*[sS][sS][hH][cC]ommand* ]] && block "git with a custom ssh command" "sets a remote shell"
          [[ $t == -* ]] && continue
          [[ -z $sub ]] && sub=$t
          if [[ $sub == config && $t == *[sS][sS][hH][cC]ommand* ]]; then
            block "git config core.sshCommand" "sets a remote shell"
          fi
        done
        return 0;;
      scc|scc-kit)
        check_scc "${w[@]:i+1}"; return 0;;
      *)
        [[ -n ${base%.exe} ]] || return 0                  # "" or a folder: not a command we know
        # $CMD, ${a}h, "$(which scc)"; a name cut from inside a substitution at its last /,
        # which keeps the ), } or ` that closes it: "$(command -v ~/bin/scc)", ${X:-/bin/scc},
        # {ssh,scc}; and a glob: ~/bin/sc?, scc-sub* ([ and [[ are the test commands)
        if [[ $base == *['$)}`?*[']* && $base != '[' && $base != '[[' ]]; then
          ask "its command name is made at run time"; return 0
        fi
        [[ $BLOCKED == *" ${base%.exe} "* ]] && block "${base%.exe}"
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
  if (( ${#words[@]} )); then
    check_words "$1" "${words[@]}"
    tripwire
  fi
  words=(); wq=(); redir=0
}

tripwire() { # a hard name left as an unquoted argument of a program the guard doesn't follow
  local k=0 prog x nxt
  while (( k < ${#words[@]} )) && [[ ${words[k]} =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; do (( k++ )); done
  prog=${words[k]:-}; prog=${prog##*/}; prog=${prog%.exe}
  [[ -z $prog || $DATA == *" $prog "* ]] && return 0
  if [[ $RUNNERS == *" $prog "* ]]; then             # it runs the string it's given: look inside
    for x in "${words[@]:k+1}"; do
      hard_text "$x" && { ask "\`$prog\` is given a command that may reach the SCC"; return 0; }
    done
    return 0
  fi
  for (( k = k + 1; k < ${#words[@]}; k++ )); do
    (( ${wq[k]:-0} )) && continue                    # quoted text is data
    x=${words[k]##*/}; x=${x%.exe}
    if [[ $HARD == *" $x "* ]]; then ask "\`$x\` is an argument of \`$prog\`, which the guard doesn't follow"; return 0; fi
    if [[ $x == scc || $x == scc-kit || $x == scc_kit ]]; then
      nxt=${words[k+1]:-}
      [[ $SCC_REMOTE$SCC_SETUP == *" $nxt "* ]] && { ask "\`scc $nxt\` is an argument of \`$prog\`"; return 0; }
    fi
  done
  return 0
}

is_shell() { # does words[] run a shell that reads commands from its input?
  local k=0 b x
  while (( k < ${#words[@]} )) && [[ ${words[k]} =~ ^[A-Za-z_][A-Za-z0-9_]*= || ${words[k]} =~ ^(sudo|env|nohup|time|exec|command)$ ]]; do
    (( k++ ))
  done
  b=${words[k]:-}; b=${b##*/}; b=${b%.exe}
  [[ $SHELLS == *" $b "* ]] || return 1
  for x in "${words[@]:k+1}"; do [[ $x =~ ^-[A-Za-z]*c[A-Za-z]*$ ]] && return 1; done
  return 0
}

paren_end() { # S I: the index of the ')' that closes the '(' at I (or the end of S)
  local s=$1 i=$2 n=${#1} level=0
  for (( ; i < n; i++ )); do
    case ${s:i:1} in
      '(') (( level++ ));;
      ')') (( level-- )); (( level == 0 )) && { echo "$i"; return; };;
    esac
  done
  echo "$(( n - 1 ))"
}

parse() { # DEPTH LINE : split a shell command line into simple commands, honouring quotes,
  # comments, line continuations, arithmetic and here-documents
  local depth=$1 s=$2 n=${#2} i c q="" word="" have=0 wquote=0 bt=0 redir=0 j delim dash sh d dl rest pre body line
  local chunk="" cb=-1             # ${s:i:1} measures all of s each time: read from a 4 KB window
  local -a words=() wq=() subs=() docs=()
  if (( depth > 6 )); then ask "it nests commands too deeply to follow"; return 0; fi
  for (( i = 0; i < n; i++ )); do
    if (( cb < 0 || i < cb || i >= cb + 4096 )); then cb=$i; chunk=${s:i:4096}; fi
    c=${chunk:i-cb:1}
    if [[ -n $q ]]; then                                   # inside quotes
      if [[ $c == "$q" ]]; then q=""
      elif [[ $q == '"' && $c == \\ ]]; then
        (( i++ ))
        [[ ${s:i:1} == $'\n' ]] || word+=${s:i:1}           # \<newline> joins lines (review C2-1)
      else
        word+=$c
        # $(...) and `...` still run inside double quotes ($((...)) is arithmetic)
        if [[ $q == '"' && $c == '`' ]]; then
          (( bt )) || subs+=("${s:i}")                     # the opening one (not its close)
          bt=$(( !bt ))
        elif [[ $q == '"' && $c == '$' && ${s:i+1:1} == '(' && ${s:i+2:1} != '(' ]]; then
          subs+=("${s:i}")
        fi
      fi
      continue
    fi
    if [[ $c == '<' && ${s:i+1:2} == '<<' ]]; then         # a here-string: the program's input
      push
      is_shell && ask "a shell reads its commands from a here-string"
      (( i += 2 )); continue
    fi
    if [[ $c == '<' && ${s:i+1:1} == '<' ]]; then          # a here-document: note its delimiter,
      push                                                 # and whether a shell reads it
      j=$(( i + 2 )); dash=0
      [[ ${s:j:1} == '-' ]] && { dash=1; (( j++ )); }
      while [[ ${s:j:1} == ' ' || ${s:j:1} == $'\t' ]]; do (( j++ )); done
      delim=""
      while (( j < n )) && [[ ${s:j:1} != [[:space:]\;\&\|\<\>\(\)] ]]; do
        [[ ${s:j:1} != [\'\"\\] ]] && delim+=${s:j:1}
        (( j++ ))
      done
      sh=0; is_shell && sh=1
      [[ -n $delim ]] && docs+=("$dash$sh$delim")
      i=$(( j - 1 ))
      continue
    fi
    if [[ $c == $'\n' && ${#docs[@]} -gt 0 ]]; then       # the bodies start on the next line
      push; simple "$depth"
      for d in "${docs[@]}"; do
        dl=${d:2}
        if [[ ${d:0:1} == 0 ]]; then                       # <<: the body ends at a line DELIM
          rest=${s:i+1}$'\n'
          if [[ $rest == "$dl"$'\n'* ]]; then body=""; i=$(( i + 1 + ${#dl} ))
          else
            pre=${rest%%$'\n'"$dl"$'\n'*}
            if [[ $pre == "$rest" ]]; then body=${s:i+1}; i=$n            # never ends: all body
            else body=$pre; i=$(( i + 1 + ${#pre} + 1 + ${#dl} )); fi
          fi
        else                                               # <<-: leading tabs don't count
          body=""
          while (( i < n )); do
            j=$(( i + 1 )); line=""
            while (( j < n )) && [[ ${s:j:1} != $'\n' ]]; do line+=${s:j:1}; (( j++ )); done
            i=$j
            [[ ${line#"${line%%[!$'\t']*}"} == "$dl" ]] && break
            body+=$line$'\n'
          done
        fi
        # a shell reading the here-document runs its text (review C2-4); anything else: data
        [[ ${d:1:1} == 1 ]] && parse "$(( depth + 1 ))" "$body"
      done
      docs=()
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
          rest=${s:i}; rest=${rest%%$'\n'*}
          (( i += ${#rest} - 1 ))
        fi;;
      ' '|$'\t'|$'\r')
        push;;
      '(')
        push
        if [[ ${s:i+1:1} == '(' && ${#words[@]} -eq 0 ]]; then        # (( arithmetic )): data
          i=$(paren_end "$s" "$i"); continue
        fi
        simple "$depth";;
      ';'|'&'|'|'|$'\n'|')')                               # ({ } group commands only as words)
        push; simple "$depth";;
      '<'|'>')
        if [[ ${s:i+1:1} == '(' ]]; then push; simple "$depth"; continue; fi   # <(cmd), >(cmd): commands
        # a redirection: a bare number just before it is its descriptor (2>), and the next word
        # its target, a file rather than a command (review C2-4)
        if (( have )) && [[ $word =~ ^[0-9]+$ ]]; then word=""; have=0; wquote=0; fi
        push
        while [[ ${s:i+1:1} == [\>\&\|] ]]; do (( i++ )); done          # >> >& >| <&
        redir=1;;
      '`')
        push
        (( ${#words[@]} )) || [[ ${s:0:i} == *'`'* ]] || ask "its command name is made at run time"
        simple "$depth";;
      '$')
        if [[ ${s:i+1:2} == '((' ]]; then                  # $(( arithmetic )): part of a word
          j=$(paren_end "$s" "$(( i + 1 ))")
          word+=${s:i:j-i+1}; have=1; i=$j
        elif [[ ${s:i+1:1} == '(' ]]; then
          push
          (( ${#words[@]} )) || ask "its command name is made at run time"
          simple "$depth"; (( i++ ))
        else word+=$c; have=1; fi;;
      *) word+=$c; have=1;;
    esac
  done
  push
  [[ -n $q ]] && ask "it has an unclosed quote"
  simple "$depth"
  local sub
  for sub in "${subs[@]}"; do
    body=$(sub_body "$sub") || ask "it has an unclosed \$( or \`"
    parse "$(( depth + 1 ))" "$body"
  done
  return 0
}

sub_body() { # '$(cmd ...) rest' or '`cmd` rest' -> cmd ... (up to the matching close, quote-aware);
  # status 1 when there is no close
  local s=$1 n=${#1} i c q="" level=1 out=""
  if [[ ${s:0:1} == '`' ]]; then
    for (( i = 1; i < n; i++ )); do
      c=${s:i:1}
      [[ $c == \\ ]] && { out+=${s:i:2}; (( i++ )); continue; }
      [[ $c == '`' ]] && { printf '%s' "$out"; return 0; }
      out+=$c
    done
    printf '%s' "$out"; return 1
  fi
  for (( i = 2; i < n; i++ )); do                       # after '$('
    c=${s:i:1}
    if [[ -n $q ]]; then
      [[ $c == "$q" ]] && q=""
    else
      case $c in
        "'"|'"') q=$c;;
        '(') (( level++ ));;
        ')') (( level-- )); (( level == 0 )) && { printf '%s' "$out"; return 0; };;
      esac
    fi
    out+=$c
  done
  printf '%s' "$out"; return 1
}

json_command() { # the "command" string of the hook's JSON input, unescaped
  local input=$1 re='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"' s
  [[ $input =~ $re ]] || return 1
  s=${BASH_REMATCH[1]}
  [[ $s == *\\* ]] || { printf '%s' "$s"; return 0; }
  if (( BASH_VERSINFO[0] < 4 )) && command -v awk > /dev/null 2>&1; then
    # bash 3.2 (macOS's /bin/bash) does ${s//a/b} in time quadratic in the matches: a 64 KB
    # command took over 30 s, the hook's whole time. awk makes the same replacements, in the
    # same order, in linear time. (The \001 goes back as "\\", one backslash in every awk.)
    printf '%s' "$s" | LC_ALL=C awk '
      NR > 1 { printf "\n" }
      { gsub(/\\\\/, "\001"); gsub(/\\n/, "\n"); gsub(/\\t/, "\t"); gsub(/\\r/, "\r")
        gsub(/\\"/, "\""); gsub(/\\\//, "/"); gsub(/\\b/, " "); gsub(/\\f/, " ")
        gsub(/\\u[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]/, " ")
        gsub(/\001/, "\\"); printf "%s", $0 }' || return 1      # awk failed: unreadable, blocked
    return 0
  fi
  s=${s//\\\\/$'\001'}                                   # whole-string replacements: fast in bash 4+
  s=${s//\\n/$'\n'}; s=${s//\\t/$'\t'}; s=${s//\\r/$'\r'}
  s=${s//\\\"/\"}; s=${s//\\\//\/}; s=${s//\\b/ }; s=${s//\\f/ }
  while [[ $s =~ \\u[0-9a-fA-F]{4} ]]; do s=${s//"${BASH_REMATCH[0]}"/ }; done   # a control character
  s=${s//$'\001'/\\}
  printf '%s' "$s"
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
cmd=$(json_command "$input") || block "(unreadable)" "couldn't be read by the guard (unexpected hook input), so it was stopped to be safe"
if [[ $tool == PowerShell ]]; then                       # not sh syntax: the tripwire over its text (C2-8)
  hard_text "$cmd" && ask "this PowerShell command names a command that reaches the SCC"
elif (( ${#cmd} > MAX_PARSE )); then                     # too long to parse in time: tripwire only
  hard_text "$cmd" && ask "it is too long to check in full and names a command that reaches the SCC"
else
  parse 0 "$cmd"
fi
if [[ -n $ASK ]]; then
  reason="The SCC kit guard couldn't tell whether this command reaches the SCC: $ASK. Commands that contact the SCC are the user's to run."
  printf '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "%s"}}\n' \
    "$(json_str "$reason")"
fi
exit 0
