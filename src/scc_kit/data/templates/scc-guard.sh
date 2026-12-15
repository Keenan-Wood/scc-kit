#!/usr/bin/env bash
# SCC kit guard for Claude Code (scc-kit @@VERSION@@; `scc init` replaces this file).
#
# A PreToolUse hook on Bash commands (registered in .claude/settings.json). It blocks the
# commands that reach the SCC or change the job record, however they are spelled:
#   ssh, scp, sftp, rsync, qsub, qdel (and the other SGE commands that act), the engine
#   scripts (scc-submit, scc-env, scc-task), and `scc submit|session|queue|fetch|cancel|
#   watch|task|keepalive|cluster|init|extension`, `scc config set|edit`;
#   through any path (~/.local/bin/scc), launcher (uv run, uvx, python3.x -I -m scc_kit,
#   wsl.exe -e, bash -c '...', env, timeout, xargs, find -exec ...) and with options
#   before the subcommand (scc config --user set). Quoted text is not a command:
#   grep -E 'ssh|rsync' and git commit -m "fix ssh" pass.
# Exit 2 blocks the command and tells Claude why; anything else lets the permission rules
# decide. It is a guard rail, not a sandbox: code Claude writes can still do anything when
# it runs (see .claude/scc.md and the README's Claude Code section).

BLOCKED=" ssh scp sftp rsync sshpass autossh mosh qsub qdel qalter qmod qrsh qlogin qhold qrls "
BLOCKED+="scc-submit scc-env scc-task scc-lib.sh "                 # single spaces: matched as ' NAME '
SCC_REMOTE=" submit session queue fetch cancel watch task keepalive cluster init extension _jobs "
JOBS_WRITE=" watch start update acct mark-fetched cancel register "

block() { # WHAT [WHY]
  echo "Blocked by the SCC kit guard (.claude/hooks/scc-guard.sh): \`$1\` ${2:-contacts the SCC or changes the job record}. The user runs these themselves; see .claude/scc.md. Suggest the command to the user instead." >&2
  exit 2
}

check_scc() { # the words after `scc`: subcommand, and config's action
  local w sub="" act=""
  for w in "$@"; do
    [[ $w == -* ]] && continue
    if [[ -z $sub ]]; then sub=$w; else act=$w; break; fi
  done
  [[ -n $sub && $SCC_REMOTE == *" $sub "* ]] && block "scc $sub"
  if [[ $sub == config && ( $act == set || $act == edit ) ]]; then
    block "scc config $act" "changes the user's settings"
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
        [[ -n $w && $JOBS_WRITE == *" $w "* ]] && block "python -m scc_kit.jobs $w"
        break
      done;;
  esac
  return 0
}

check_words() { # DEPTH WORD... : one simple command
  local depth=$1; shift
  local -a w=("$@")
  local n=${#w[@]} i=0 base t
  (( depth > 6 )) && return 0
  while (( i < n )); do
    t=${w[i]}
    base=${t##*/}
    case $base in
      GIT_SSH=*|GIT_SSH_COMMAND=*|RSYNC_RSH=*) block "${t%%=*}=..." "sets a remote shell";;
    esac
    if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then (( i++ )); continue; fi    # VAR=value
    case $base in
      sudo|doas|env|nohup|nice|time|exec|stdbuf|timeout|watch|caffeinate|unbuffer|then|do|else|elif|if|while|until|'!'|'{'|'}'|setsid|ionice|chrt|taskset)
        (( i++ ))
        while (( i < n )); do
          t=${w[i]}
          if [[ $t =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
            [[ ${t%%=*} == GIT_SSH* || ${t%%=*} == RSYNC_RSH ]] && block "${t%%=*}=..." "sets a remote shell"
            (( i++ )); continue
          fi
          case $t in
            -u|-g|-n|-s|-k|-C|-p|-c|--signal|--kill-after|--user|--group|-i) [[ $base =~ ^(sudo|doas|nice|timeout|ionice|chrt|taskset|watch)$ ]] && (( i++ )); (( i++ ));;
            -*) (( i++ ));;
            [0-9]*) [[ $base =~ ^(timeout|nice|chrt|taskset)$ ]] && (( i++ )) || break;;
            *) break;;
          esac
        done
        continue;;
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
            -d|--distribution|-u|--user|--cd) (( i += 2 ));;
            *) (( i++ ));;
          esac
        done
        continue;;
      bash|sh|zsh|dash|ksh|bash.exe|sh.exe)
        (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          [[ ${w[i]} =~ ^-[A-Za-z]*n[A-Za-z]*$ ]] && return 0             # -n: syntax check, runs nothing
          if [[ ${w[i]} =~ ^-[A-Za-z]*c[A-Za-z]*$ ]]; then              # -c, -lc, -ic: a command string
            parse "$(( depth + 1 ))" "${w[i+1]:-}"; return 0
          fi
          [[ ${w[i]} == -o || ${w[i]} == +o ]] && (( i++ ))
          (( i++ ))
        done
        continue;;                                                     # bash SCRIPT: check its name
      source|.)
        (( i++ )); continue;;
      uv|uv.exe)
        (( i++ ))
        [[ ${w[i]:-} == tool ]] && (( i++ ))
        [[ ${w[i]:-} == run ]] && (( i++ ))
        while (( i < n )) && [[ ${w[i]} == -* ]]; do
          case ${w[i]} in --with|--from|--python|-p|--project|--directory|--group|--extra|--package|--env-file) (( i++ ));; esac
          (( i++ ))
        done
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
      git|git.exe)
        for t in "${w[@]:i+1}"; do
          [[ $t == *sshCommand* || $t == *GIT_SSH* ]] && block "git with a custom ssh command" "sets a remote shell"
        done
        return 0;;
      scc|scc-kit)
        check_scc "${w[@]:i+1}"; return 0;;
      *)
        [[ -n ${base%.exe} ]] || return 0                  # "" or a folder: not a command we know
        [[ $BLOCKED == *" ${base%.exe} "* ]] && block "${base%.exe}"
        return 0;;
    esac
  done
  return 0
}

parse() { # DEPTH LINE : split a shell command line into simple commands, honouring quotes
  # and here-documents (their text is data, not commands)
  local depth=$1 s=$2 n=${#2} i c q="" word="" have=0 j delim line dash
  local -a words=() subs=() docs=()
  (( depth > 6 )) && return 0
  for (( i = 0; i < n; i++ )); do
    c=${s:i:1}
    # a here-document: note its delimiter; the body is skipped at the end of this line
    if [[ -z $q && $c == '<' && ${s:i+1:1} == '<' && ${s:i+2:1} != '<' ]]; then
      if (( have )); then words+=("$word"); word=""; have=0; fi
      j=$(( i + 2 )); dash=0
      [[ ${s:j:1} == '-' ]] && { dash=1; (( j++ )); }
      while [[ ${s:j:1} == ' ' || ${s:j:1} == $'\t' ]]; do (( j++ )); done
      delim=""
      while (( j < n )) && [[ ${s:j:1} != [[:space:]\;\&\|\<\>\(\)] ]]; do
        [[ ${s:j:1} != [\'\"\\] ]] && delim+=${s:j:1}
        (( j++ ))
      done
      [[ -n $delim ]] && docs+=("$dash$delim")
      i=$(( j - 1 ))
      continue
    fi
    if [[ -z $q && $c == $'\n' && ${#docs[@]} -gt 0 ]]; then
      if (( have )); then words+=("$word"); word=""; have=0; fi
      (( ${#words[@]} )) && check_words "$depth" "${words[@]}"
      words=()
      local d
      for d in "${docs[@]}"; do                            # skip each body up to its delimiter line
        while (( i < n )); do
          j=$(( i + 1 )); line=""
          while (( j < n )) && [[ ${s:j:1} != $'\n' ]]; do line+=${s:j:1}; (( j++ )); done
          i=$j
          [[ ${d:0:1} == 1 ]] && line=${line#"${line%%[!$'\t']*}"}
          [[ $line == "${d:1}" ]] && break
        done
      done
      docs=()
      continue
    fi
    if [[ -n $q ]]; then                                   # inside quotes
      if [[ $c == "$q" ]]; then q=""
      elif [[ $q == '"' && $c == '\' ]]; then (( i++ )); word+=${s:i:1}
      else
        word+=$c
        # $(...) and `...` still run inside double quotes
        if [[ $q == '"' && ( $c == '`' || ( $c == '$' && ${s:i+1:1} == '(' ) ) ]]; then subs+=("${s:i}"); fi
      fi
      continue
    fi
    case $c in
      "'"|'"') q=$c; have=1;;
      '\') (( i++ )); word+=${s:i:1}; have=1;;
      ' '|$'\t'|$'\r')
        if (( have )); then words+=("$word"); word=""; have=0; fi;;
      ';'|'&'|'|'|$'\n'|'('|')'|'`'|'<'|'>')     # ({ } group commands only as words: below)
        if (( have )); then words+=("$word"); word=""; have=0; fi
        (( ${#words[@]} )) && check_words "$depth" "${words[@]}"
        words=();;
      '$')
        if [[ ${s:i+1:1} == '(' ]]; then
          if (( have )); then words+=("$word"); word=""; have=0; fi
          (( ${#words[@]} )) && check_words "$depth" "${words[@]}"
          words=(); (( i++ ))
        else word+=$c; have=1; fi;;
      *) word+=$c; have=1;;
    esac
  done
  if (( have )); then words+=("$word"); fi
  (( ${#words[@]} )) && check_words "$depth" "${words[@]}"
  local sub
  for sub in "${subs[@]}"; do
    parse "$(( depth + 1 ))" "$(sub_body "$sub")"
  done
  return 0
}

sub_body() { # '$(cmd ...) rest' or '`cmd` rest' -> cmd ... (up to the matching close, quote-aware)
  local s=$1 n=${#1} i c q="" level=1 out=""
  if [[ ${s:0:1} == '`' ]]; then
    for (( i = 1; i < n; i++ )); do
      c=${s:i:1}
      [[ $c == '\' ]] && { out+=${s:i:2}; (( i++ )); continue; }
      [[ $c == '`' ]] && break
      out+=$c
    done
    printf '%s' "$out"; return
  fi
  for (( i = 2; i < n; i++ )); do                       # after '$('
    c=${s:i:1}
    if [[ -n $q ]]; then
      [[ $c == "$q" ]] && q=""
    else
      case $c in
        "'"|'"') q=$c;;
        '(') (( level++ ));;
        ')') (( level-- )); (( level == 0 )) && break;;
      esac
    fi
    out+=$c
  done
  printf '%s' "$out"
}

json_command() { # the "command" string of the hook's JSON input, unescaped
  local input=$1 re='"command"[[:space:]]*:[[:space:]]*"(([^"\\]|\\.)*)"' s out="" i c n
  [[ $input =~ $re ]] || return 1
  s=${BASH_REMATCH[1]}; n=${#s}
  for (( i = 0; i < n; i++ )); do
    c=${s:i:1}
    if [[ $c == '\' ]]; then
      (( i++ )); c=${s:i:1}
      case $c in
        n) out+=$'\n';; t) out+=$'\t';; r) out+=$'\r';;
        u) out+=' '; (( i += 4 ));;                     # a control character: a separator here
        *) out+=$c;;
      esac
    else out+=$c; fi
  done
  printf '%s' "$out"
}

input=$(cat)
[[ $input == *'"tool_name"'*'"Bash"'* || $input != *'"tool_name"'* ]] || exit 0
cmd=$(json_command "$input") || exit 0
parse 0 "$cmd"
exit 0
