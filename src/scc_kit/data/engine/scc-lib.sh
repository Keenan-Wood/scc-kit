# shellcheck shell=bash
# shellcheck disable=SC2034  # it sets variables for the scripts that source it
# scc-lib.sh — shared by scc-submit and scc-preview; sourced from the project root under
# `set -euo pipefail`, with the configuration in the environment (set by the scc command).
# LOCAL ONLY: nothing in this file contacts the SCC (no ssh, no rsync to a remote), so
# scc-preview, which uses only this, is safe for Claude Code to run.
#
#   prepare_job SCRIPT   checks + summary + upload preview; dies on errors. Sets: script P hrt
#                        t tc ntasks slots buyin gpus gpu_c gpu_type gpu_mem ENV_KEY ENVS
#                        ENV_PLAN ENV_MODULES INCLUDES EXCLUDES BASE_EXCLUDES UPLOAD_BYTES
#                        RESULTS_BYTES

die()  { echo "✗ $*" >&2; exit 1; }
# The build job for envs that need compiling (scc-env): cores and h_rt.
ENV_BUILD_CORES=4
ENV_BUILD_HRT=2:00:00
warn() { echo "! $*"; }
sha256() { # [FILE...]: sha256sum's output (older macOS has only shasum)
  if command -v sha256sum > /dev/null 2>&1; then sha256sum "$@"; else shasum -a 256 "$@"; fi
}
run_limited() { # SECS CMD...: CMD's status; non-zero if it was stopped after SECS
  local secs=$1 pid w rc=0; shift
  if command -v timeout > /dev/null 2>&1; then timeout "$secs" "$@"; return; fi
  "$@" & pid=$!                                             # macOS has no timeout(1)
  ( sleep "$secs"; kill "$pid" ) > /dev/null 2>&1 & w=$!    # its sleep never holds our output
  wait "$pid" 2> /dev/null || rc=$?                         # (no "Terminated" from the shell)
  kill "$w" 2> /dev/null || true
  wait "$w" 2> /dev/null || true                            # reaped here, quietly
  return "$rc"
}
secs() { # SGE time (seconds, or H:M:S where an empty field is 0: 100::0 = 100 h) -> seconds;
  # anything else prints nothing and returns 1, so a caller can't mistake it for a small value.
  # Fields are bounded, so a huge value can't overflow into a small one (review E2-15).
  if [[ $1 =~ ^[0-9]{1,10}$ ]]; then echo $((10#$1)); return 0; fi
  [[ $1 =~ ^([0-9]{0,7}):([0-9]{0,7}):([0-9]{0,7})$ ]] || return 1
  echo $(( 10#${BASH_REMATCH[1]:-0} * 3600 + 10#${BASH_REMATCH[2]:-0} * 60 + 10#${BASH_REMATCH[3]:-0} ))
}
# SSH options for every kit connection. An idle master with no traffic gets dropped
# silently by firewalls/NAT (or by sleep and network changes); the next ssh through it
# then hangs ~15 min until TCP gives up. Keepalives stop the drop and let a dead master
# exit within ~3 min; ConnectTimeout makes "no network/VPN" fail in 20 s.
SSH_OPTS=(-o ServerAliveInterval=60 -o ServerAliveCountMax=3 -o ConnectTimeout=20)
# SCC_BATCH=1 (set by the watcher): only use an open session, never attempt a login
if [[ ${SCC_BATCH:-} == 1 ]]; then SSH_OPTS+=(-o BatchMode=yes); fi
export RSYNC_RSH="ssh ${SSH_OPTS[*]}"

human() { # bytes -> "12.3 MB"
  awk -v b="$1" 'BEGIN { split("B KB MB GB TB", u); i = 1
    while (b >= 1024 && i < 5) { b /= 1024; i++ }
    if (i == 1) printf "%.0f %s", b, u[i]; else printf "%.1f %s", b, u[i] }'
}

local_envs() { # project-relative dirs holding a venv (pyvenv.cfg) or conda env (conda-meta/).
  # find's errors stay visible, and a failed search says so: an env it missed would be uploaded.
  # (-print and sed, not GNU find's -printf, which macOS's find lacks)
  local prune=(-path ./.git -o -name node_modules -o -name site-packages) d
  for d in $FETCH_DIRS; do prune+=(-o -path "./$d"); done
  { find . \( "${prune[@]}" \) -prune -o \( -name pyvenv.cfg -o -name conda-meta \) -print \
      || echo "! couldn't search every folder for local Python envs (find's message is above): an env it missed would be uploaded" >&2; } \
    | sed -e 's|/[^/]*$||' -e 's|^\./||' | awk '$0 != "."' | sort -u
}

# Upload rules. BASE_EXCLUDES are never uploaded, not even through SCC-INCLUDE: kit/editor
# state, FETCH_DIRS (results on the SCC must never be overwritten), local Python envs
# (they only work on the machine that built them; jobs get theirs from scc-env), and
# SECRET_EXCLUDES: credentials and keys have no business on a shared cluster.
# EXCLUDES = BASE_EXCLUDES + the project's .sccignore.
# Lower case; matched in any case (a Windows drive doesn't tell .ENV from .env), and at any
# depth: a pattern with an inner / (.config/gcloud/) matches that path below any folder.
SECRETS=(
  .env '.env.*' '*.env' .envrc .netrc _netrc .git-credentials .pypirc .pgpass .my.cnf .s3cfg
  .boto rclone.conf .vault-token kaggle.json credentials.json 'client_secret*.json' token.json
  token.pickle 'service-account*.json' .renviron .rhistory .bash_history .python_history
  .psql_history '*.tfstate' '*.tfstate.*' '*.tfvars' .terraformrc .npmrc .yarnrc.yml pip.conf
  .condarc .databrickscfg .htpasswd
  .ssh/ .aws/ .azure/ .gnupg/ .docker/ .kube/ .kaggle/ .huggingface/ .secrets/ .terraform/ .pip/
  .config/gcloud/ .config/gh/ .cache/huggingface/ .streamlit/secrets.toml
  '*.pem' '*.key' '*.p12' '*.pfx' '*.ppk' '*.kdbx' '*.jks' '*.keystore' '*.ovpn' '*.gpg'
  'id_rsa*' 'id_dsa*' 'id_ecdsa*' 'id_ed25519*'
)
any_case() { # rsync patterns are case-sensitive: .env -> .[eE][nN][vV]
  local s=$1 out="" c i k L=abcdefghijklmnopqrstuvwxyz U=ABCDEFGHIJKLMNOPQRSTUVWXYZ
  for (( i = 0; i < ${#s}; i++ )); do              # (bash 3.2, macOS's /bin/bash, has no ${c^^})
    c=${s:i:1}
    if [[ $L == *"$c"* ]]; then k=${L%%"$c"*}; out+="[$c${U:${#k}:1}]"; else out+=$c; fi
  done
  printf '%s' "$out"
}
is_secret() { # PATH (project-relative) -> status 0 and the pattern on stdout if it's credentials
  local p s part parts
  p=$(printf '%s' "$1" | LC_ALL=C tr '[:upper:]' '[:lower:]')   # no ${1,,} in bash 3.2
  IFS=/ read -ra parts <<< "$p"
  for s in "${SECRETS[@]}"; do
    s=${s%/}
    if [[ $s == */* ]]; then
      if [[ /$p/ == */"$s"/* ]]; then printf '%s' "$s"; return 0; fi
      continue
    fi
    for part in ${parts[@]+"${parts[@]}"}; do
      # shellcheck disable=SC2053  # $s is a pattern
      if [[ $part == $s ]]; then printf '%s' "$s"; return 0; fi
    done
  done
  return 1
}
build_excludes() {
  local d
  BASE_EXCLUDES=(--exclude .git/ --exclude .venv/ --exclude __pycache__/ --exclude node_modules/
                 --exclude .claude/ --exclude .vscode/ --exclude .scc/ --exclude /.envs/
                 --exclude /.scc-kit/ --exclude '*.vsix'
                 --exclude .DS_Store --exclude '._*' --exclude .Spotlight-V100/ --exclude .Trashes/
                 --exclude .fseventsd/ --exclude .TemporaryItems/)
  # not anchored with a leading /: rsync then matches the pattern at the end of any path, so
  # app/.streamlit/secrets.toml is kept back too (review E2-11)
  for d in "${SECRETS[@]}"; do BASE_EXCLUDES+=(--exclude "$(any_case "$d")"); done
  # only the top-level folders: src/pkg/results/ is code and is uploaded (review E-4)
  for d in $FETCH_DIRS; do BASE_EXCLUDES+=(--exclude "/$d/"); done
  ENVS=()                                         # (no mapfile in bash 3.2)
  while IFS= read -r d; do ENVS+=("$d"); done < <(local_envs)
  for d in ${ENVS[@]+"${ENVS[@]}"}; do BASE_EXCLUDES+=(--exclude "/$d/"); done
  EXCLUDES=("${BASE_EXCLUDES[@]}")
  if [[ -f .sccignore ]]; then EXCLUDES+=(--exclude-from .sccignore); fi
  return 0
}

check_sccignore() { # sets errs=1 on problems rsync would silently get wrong
  [[ -f .sccignore ]] || return 0
  local bad
  if grep -q $'\r' .sccignore; then
    echo "✗ .sccignore has Windows (CRLF) line endings: its patterns would match nothing; switch it to LF"
    errs=1
  fi
  bad=$(grep -nE '^[[:space:]]*!' .sccignore | cut -d: -f1 | paste -sd, -) || true
  if [[ -n $bad ]]; then
    echo "✗ .sccignore line(s) $bad start with '!': rsync can't re-include that way (a bare '!' clears"
    echo "  the whole list). To upload an ignored path for one job, add '# SCC-INCLUDE: path' to the job."
    errs=1
  fi
  return 0
}

code_matches() { # ERE FILE: does a line that isn't a comment match?
  awk -v re="$1" '!/^[[:space:]]*#/ && $0 ~ re { found = 1 } END { exit !found }' "$2"
}

companion_files() { # SCRIPT -> the literal TASKS= / UNITS= paths it reads, one per line (a
  # value with a variable, such as ${TASKS:-jobs/x.tasks}, isn't listed: it can't be read here)
  sed -nE "s/^(TASKS|UNITS)=[\"']?([^\"' #\$]+).*/\\2/p" "$1"
}

check_task_lines() { # an array of TASKS with CHUNK covers every command (review E-11)
  local tasks chunk n need raw
  # awk 'NR == 1', not head -1: head exits early, and under pipefail the writer's SIGPIPE
  # would fail the pipeline (review E2-1)
  raw=$(sed -nE 's/^TASKS=//p' "$script" | awk 'NR == 1')
  [[ -n $raw ]] || return 0
  if [[ $raw == *'$'* ]]; then                         # e.g. TASKS=${TASKS:-jobs/x.tasks} (E2-8)
    warn "TASKS=$raw uses a variable: the kit can't check that -t covers its lines"
    return 0
  fi
  tasks=$(sed -nE "s/^TASKS=[\"']?([^\"' #]+).*/\\1/p" "$script" | awk 'NR == 1')
  [[ -n $tasks ]] || return 0
  if [[ ! -f $tasks ]]; then echo "✗ TASKS=$tasks: not found"; errs=1; return 0; fi
  n=$(grep -cvE '^[[:space:]]*(#|$)' "$tasks" || true)
  (( n > 0 )) || { echo "✗ $tasks has no commands"; errs=1; return 0; }
  chunk=$(sed -nE 's/^CHUNK=([0-9]+).*/\1/p' "$script" | awk 'NR == 1')
  [[ -n $t && $chunk =~ ^[1-9][0-9]*$ && $t =~ ^1-([0-9]+)$ ]] || return 0
  need=$(( (n + chunk - 1) / chunk ))
  if (( ntasks < need )); then
    echo "✗ $tasks has $n commands, but -t $t × CHUNK=$chunk runs only $(( ntasks * chunk )): use -t 1-$need"; errs=1
  elif (( ntasks > need )); then
    warn "-t $t gives $ntasks tasks; $n commands with CHUNK=$chunk need $need: the other tasks run nothing (use -t 1-$need)"
  fi
  return 0
}

upload_set() { # what submit would upload, by a local rsync dry run (no SCC contact), into
  # UPLOAD_DIR: set.txt (size and name per file), names.txt, err.txt; UPLOAD_RC is rsync's status
  UPLOAD_DIR=$(mktemp -d)
  trap 'rm -rf "${UPLOAD_DIR:-}"' EXIT
  UPLOAD_RC=0
  "${SCC_KIT_RSYNC:-rsync}" -an --out-format='%l %n' "${EXCLUDES[@]}" ./ "$UPLOAD_DIR/set/" > "$UPLOAD_DIR/all.txt" \
    2> "$UPLOAD_DIR/err.txt" || UPLOAD_RC=$?
  grep -v '/$' "$UPLOAD_DIR/all.txt" > "$UPLOAD_DIR/set.txt" || true
  cut -d' ' -f2- "$UPLOAD_DIR/set.txt" > "$UPLOAD_DIR/names.txt"
}

check_companion_uploaded() { # the TASKS/UNITS file the job reads is in the upload (review E-11),
  # judged from the real upload set: rsync also skips a file whose folder .sccignore excludes,
  # which asking rsync about the file alone doesn't show (review E2-7)
  local f p inc
  (( UPLOAD_RC == 0 || UPLOAD_RC == 24 )) || return 0       # the preview reports rsync's error
  while IFS= read -r f; do
    f=${f#./}
    [[ -f $f ]] || continue
    inc=0
    for p in ${INCLUDES[@]+"${INCLUDES[@]}"}; do [[ $f == "$p" || $f == "$p"/* ]] && inc=1; done
    (( inc )) && continue
    if ! grep -qxF -- "$f" "$UPLOAD_DIR/names.txt"; then
      echo "✗ $f isn't uploaded (.sccignore excludes it or its folder): the job would read an old copy on the SCC, or none"
      errs=1
    fi
  done < <(companion_files "$script")
  return 0
}

job_includes() { # '# SCC-INCLUDE: a/ b.csv  # note' lines of SCRIPT -> INCLUDES (validated)
  INCLUDES=()
  local line p d words
  while IFS= read -r line; do
    line=${line%%[[:space:]]#*}                   # a trailing ' # comment' (a '#' inside a path stays)
    set -f
    # shellcheck disable=SC2206  # split on purpose; set -f stops globbing
    words=($line)
    set +f
    for p in ${words[@]+"${words[@]}"}; do
      p=${p#./}; p=${p%/}
      if [[ -z $p || $p == . || $p == /* || $p =~ (^|/)\.\.(/|$) ]]; then
        echo "✗ SCC-INCLUDE '$p': must be a path inside the project"; errs=1; continue
      fi
      if [[ ! -e $p ]]; then echo "✗ SCC-INCLUDE $p: not found"; errs=1; continue; fi
      local s
      if s=$(is_secret "$p"); then
        echo "✗ SCC-INCLUDE $p: looks like credentials or a key ($s), which are never uploaded"
        errs=1; continue
      fi
      for d in $FETCH_DIRS; do
        if [[ $p == "$d" || $p == "$d"/* ]]; then
          echo "✗ SCC-INCLUDE $p: inside $d/, which is never uploaded (it holds results fetched from the SCC)"
          errs=1; continue 2
        fi
      done
      INCLUDES+=("$p")
    done
  done < <(sed -nE 's/^#[[:space:]]*SCC-INCLUDE:[[:space:]]*//p' "$1")
  return 0
}

job_results() { # '# SCC-RESULTS: 2G  # note' of SCRIPT -> RESULTS_BYTES (empty: no estimate)
  # (scc_kit/quota.py reads it; submit compares it and the upload with remote_dir's quota)
  local out
  RESULTS_BYTES=""
  grep -qE '^#[[:space:]]*SCC-RESULTS:' "$1" || return 0
  if out=$("$SCC_PY" -m scc_kit.quota results "$1" 2>&1); then RESULTS_BYTES=$out
  else echo "✗ $out"; errs=1; fi
  return 0
}

upload_preview() { # what submit would upload (from upload_set): sizes, the largest files, includes
  local tmp=$UPLOAD_DIR n bytes p extra rc=$UPLOAD_RC
  if (( rc != 0 && rc != 24 )); then                  # 24: files vanished meanwhile (harmless)
    head -5 "$tmp/err.txt" | sed 's/^/   /'
    die "rsync couldn't work out the upload set (exit $rc; e.g. a bad .sccignore line): job not submitted"
  fi
  n=$(( $(wc -l < "$tmp/set.txt") ))
  bytes=$(awk '{ s += $1 } END { printf "%.0f", s }' "$tmp/set.txt")
  echo " upload set: $n files, $(human "$bytes")$([[ -f .sccignore ]] || echo '   (no .sccignore)')  (rsync sends only changes)"
  # sorted into a file first: `sort | head -5` dies of SIGPIPE under pipefail once the list
  # outgrows the pipe buffer (about 900 files; review E2-1)
  sort -rn -o "$tmp/sorted.txt" "$tmp/set.txt"
  head -5 "$tmp/sorted.txt" | while read -r sz name; do
    printf '   %9s  %s\n' "$(human "$sz")" "$name"
  done
  for p in ${INCLUDES[@]+"${INCLUDES[@]}"}; do
    rc=0
    "${SCC_KIT_RSYNC:-rsync}" -anR --out-format='%l %n' "${BASE_EXCLUDES[@]}" -- "$p" "$tmp/inc/" > "$tmp/inc_all.txt" \
      2> "$tmp/inc_err.txt" || rc=$?
    if (( rc != 0 && rc != 24 )); then                # an error isn't "already in the upload set"
      head -5 "$tmp/inc_err.txt" | sed 's/^/   /'
      die "rsync couldn't list SCC-INCLUDE $p (exit $rc): job not submitted"
    fi
    grep -v '/$' "$tmp/inc_all.txt" > "$tmp/inc.txt" || true
    extra=$(awk 'FILENAME == ARGV[1] { seen[$0]; next }
                 { sz = $1; sub(/^[0-9]+ /, ""); if (!($0 in seen)) { n++; b += sz } }
                 END { printf "%d %.0f", n, b }' "$tmp/names.txt" "$tmp/inc.txt")
    if [[ ${extra% *} == 0 ]]; then
      warn "SCC-INCLUDE $p: already in the upload set (not ignored), so that line isn't needed"
    else
      echo " + SCC-INCLUDE $p: ${extra% *} files, $(human "${extra#* }")"
      bytes=$(( bytes + ${extra#* } ))
    fi
  done
  if (( bytes > ${UPLOAD_WARN_MB:-500} * 1048576 )); then
    warn "upload is $(human "$bytes"), over UPLOAD_WARN_MB=${UPLOAD_WARN_MB:-500}: add large paths jobs don't read to .sccignore"
  fi
  UPLOAD_BYTES=$bytes
  return 0
}

# GPU requests (BU: -l gpus=N is required for GPU nodes; gpu_c, the minimum compute capability, is
# preferred over gpu_type; gpu_type takes no memory suffix; the scheduler sets CUDA_VISIBLE_DEVICES
# and jobs must not change it; shared GPU jobs run at most 48 h). The per-job/concurrent GPU cap
# and the cores-per-GPU cap are the kit's (BU states none): GPU nodes have 4 GPUs and ~32 cores.
check_gpus() { # uses gpus gpu_c gpu_type gpu_mem slots t tc hrt hrt_s script; sets errs=1 on problems
  local maxg=${MAX_GPUS:-4} sharedg=${SHARED_GPUS:-2} cpg=${MAX_CORES_PER_GPU:-8} n k
  GPU_SNAPSHOT=()
  if [[ -z $gpus ]]; then
    if [[ -n $gpu_c$gpu_type$gpu_mem ]]; then
      echo "✗ gpu_c/gpu_type/gpu_memory given without '-l gpus=N': no GPU would be assigned"; errs=1
    fi
    return 0
  fi
  if ! [[ $gpus =~ ^[0-9]+$ ]] || (( 10#$gpus < 1 || 10#$gpus > maxg )); then
    echo "✗ -l gpus=$gpus: must be a whole number from 1 to $maxg (MAX_GPUS)"; errs=1; return 0
  fi
  n=$((10#$gpus))
  if (( slots > n * cpg )); then
    echo "✗ $slots cores for $n GPU(s): at most $cpg cores per GPU (MAX_CORES_PER_GPU)"; errs=1
  fi
  if [[ -n $t && $tc =~ ^[0-9]+$ ]] && (( tc * n > maxg )); then
    echo "✗ -tc $tc x $n GPU(s) per task = $((tc * n)) GPUs at once: at most $maxg (MAX_GPUS)"; errs=1
  fi
  # SCC quota shared_gpu_queue_limits: each user holds at most SHARED_GPUS GPUs at once in the
  # shared GPU queues; beyond that only idle buy-in GPUs (*-pub queues) can start more work.
  if (( n > sharedg )); then
    warn "$n GPUs exceed the $sharedg GPUs per user of the shared GPU queues: this job can only run on idle buy-in nodes (*-pub queues) and may wait a long time"
  elif [[ -n $t && $tc =~ ^[0-9]+$ ]] && (( tc * n > sharedg )); then
    k=$((sharedg / n))
    warn "only $k task(s) run at once in the shared GPU queues ($sharedg GPUs per user); the other tasks wait unless idle buy-in GPUs are free. Base EXPECT on $k at a time"
  fi
  if [[ -n $gpu_c && ! $gpu_c =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    echo "✗ -l gpu_c=$gpu_c: expected a compute capability such as 7.0"; errs=1
  fi
  if [[ $gpu_type =~ -[0-9]+G$ ]]; then
    echo "✗ -l gpu_type=$gpu_type: drop the memory suffix (e.g. A100, not A100-80G); use -l gpu_memory=80G for memory"; errs=1
  fi
  if [[ -n $gpu_mem && ! $gpu_mem =~ ^[0-9]+G$ ]]; then
    echo "✗ -l gpu_memory=$gpu_mem: expected whole gigabytes such as 40G"; errs=1
  fi
  if [[ -n $hrt_s ]] && (( hrt_s > 48 * 3600 )); then
    if (( buyin )); then   # BU's 48 h is for shared nodes; a buy-in group's own GPUs may differ (E-27)
      warn "h_rt=$hrt: GPU jobs on shared nodes run at most 48:00:00; this one needs your buy-in GPUs to allow longer"
    else
      echo "✗ h_rt=$hrt: GPU jobs on shared nodes run at most 48:00:00"; errs=1
    fi
  fi
  # one awk, not grep | grep -q: under pipefail an early-exiting grep -q can fail the pipeline
  if code_matches '(^|[;&|(])[[:space:]]*(export[[:space:]]+|env[[:space:]]+)?CUDA_VISIBLE_DEVICES=' "$script"; then
    echo "✗ the script sets CUDA_VISIBLE_DEVICES: the scheduler sets it to the assigned GPUs, which the code sees as $( ((n == 1)) && echo 'device 0' || echo "devices 0..$((n - 1))")"; errs=1
  fi
  if [[ -z $gpu_c$gpu_type ]]; then
    warn "no '-l gpu_c=X.Y': any GPU may be assigned, including old ones; add the lowest compute capability the code supports"
  elif [[ -z $gpu_c ]]; then
    warn "gpu_type without gpu_c: RCS recommends '-l gpu_c=X.Y' so the job can also run on newer GPUs"
  fi
  # Against the cluster snapshot (scc cluster; local file, no SCC contact): which GPUs match,
  # how many are free. Warnings now; the ' GPUs on the SCC' line goes in the summary.
  local line
  while IFS= read -r line; do
    if [[ $line == '! '* ]]; then echo "$line"; else GPU_SNAPSHOT+=("$line"); fi
  done < <("$SCC_PY" -m scc_kit.cluster gpu-check "$n" "$gpu_c" "$gpu_type" "$gpu_mem" 2>/dev/null || true)
  return 0
}

# Worker pools (a script that runs "$SCC_KIT/scc_pool.py"): the units file, BUDGET and
# DEADLINE against h_rt, the array size; scc_kit.pool check-job does the work. Errors and warnings are
# printed now, the key points (" pool ...") with the summary.
check_pool() { # uses script hrt ntasks tc; sets errs=1 and POOL_POINTS
  POOL_POINTS=""
  code_matches 'scc_pool[.]py' "$script" || return 0
  local out line tcn=0
  [[ $tc =~ ^[0-9]+$ ]] && tcn=$tc
  out=$("$SCC_PY" -m scc_kit.pool check-job "$script" --hrt "$hrt" --ntasks "$ntasks" --tc "$tcn" 2>&1) || errs=1
  while IFS= read -r line; do
    if [[ $line == ' pool'* ]]; then POOL_POINTS+="$line"$'\n'
    elif [[ -n $line ]]; then echo "$line"; fi
  done <<< "$out"
  return 0
}

prepare_job() {
  script=${1:-}
  script=${script//\\//}            # Windows-opened folder: VS Code passes jobs\x.sh
  [[ -f $script ]] || die "usage: scc-submit [--check] JOB_SCRIPT   (or: scc-preview JOB_SCRIPT)"
  [[ $script != /* && $script != ../* && $script != [A-Za-z]:* ]] || die "job script must be inside this project"

  # ---- parse #$ directives ----
  P=""; cwd=0; buyin=0; hrt=""; t=""; tc=""; pe=""; slots=1; errs=0; hold_jid=""; job_vars=""
  gpus=""; gpu_c=""; gpu_type=""; gpu_mem=""
  local line r res
  set -f
  while read -r line; do
    # shellcheck disable=SC2086  # split into words on purpose (set -f: no globbing)
    set -- ${line#'#$'}
    while (( $# )); do
      case $1 in
        '#'*) break;;                                   # trailing comment
        -P)  P=${2:-};  shift 2 || shift;;
        -cwd) cwd=1; shift;;
        -t)  t=${2:-};  shift 2 || shift;;
        -tc) tc=${2:-}; shift 2 || shift;;
        -hold_jid) hold_jid=${2:-}; shift 2 || shift;;  # kept when the kit adds its own (E2-10)
        -v)  job_vars+=${job_vars:+,}${2:-}; shift 2 || shift;;   # passed with the kit's own -v
        -pe) pe=${2:-}; slots=${3:-1}; shift 3 || shift $#;;
        -l)  IFS=, read -ra res <<< "${2:-}"
             for r in ${res[@]+"${res[@]}"}; do
               case $r in
                 buyin|buyin=[Tt][Rr][Uu][Ee]|buyin=1) buyin=1;;
                 h_rt=*) hrt=${r#h_rt=};;
                 gpus=*) gpus=${r#gpus=};;
                 gpu_c=*) gpu_c=${r#gpu_c=};;
                 gpu_type=*) gpu_type=${r#gpu_type=};;
                 gpu_memory=*) gpu_mem=${r#gpu_memory=};;
               esac
             done
             shift 2 || shift;;
        *) shift;;
      esac
    done
  done < <(grep -E '^#\$' "$script" || true)
  set +f

  # ---- checks ----
  # h_rt in seconds, read once; an unreadable value is an error (never a silent pass)
  hrt_s=""
  if [[ -n $hrt ]] && ! hrt_s=$(secs "$hrt"); then
    echo "✗ can't read h_rt=$hrt: expected HH:MM:SS (e.g. 12:00:00) or seconds"; errs=1; hrt_s=""
  fi
  [[ $(head -1 "$script") == '#!/bin/bash -l'* ]] || warn "first line should be '#!/bin/bash -l' (needed for module load)"
  (( cwd )) || warn "no '#\$ -cwd': the job will start in your home directory, not the project"
  [[ -z $(tail -c1 "$script") ]] || { echo "✗ file must end with a newline"; errs=1; }
  if grep -q $'\r' "$script"; then   # e.g. saved from a Windows-opened VS Code window
    echo "✗ job script has Windows (CRLF) line endings: click 'CRLF' in the VS Code status bar, choose LF, save"
    errs=1
  fi
  # core pinning from scc-kit 1.3.0 and earlier read SGE_TASK_ID as a number; Grid Engine sets it
  # to "undefined" in a single job, which then stopped on nodes that don't confine it (1.3.1)
  if [[ -z $t ]] && grep -qF 'int(os.environ.get("SGE_TASK_ID", "1"))' "$script"; then
    echo "✗ its core pinning (from scc-kit 1.3.0 or earlier) stops a single job on some nodes (\"could not choose cores\"): make the script again with scc new, from its spec"
    errs=1
  fi
  local f
  while IFS= read -r f; do                         # the tasks or units file this job reads
    if [[ -f $f ]] && grep -q $'\r' "$f"; then
      warn "$f has Windows (CRLF) line endings: its commands would end in a stray CR on the SCC; switch it to LF"
    fi
  done < <(companion_files "$script")
  if [[ -n $hold_jid && ! $hold_jid =~ ^[A-Za-z0-9_.*,-]+$ ]]; then
    echo "✗ -hold_jid $hold_jid: expected job IDs or names, separated by commas"; errs=1
  fi
  # The kit passes its own settings with qsub -v, and a command-line option may replace the
  # script's (as -hold_jid's does, E2-10), so submit passes the script's -v settings with the
  # kit's own: NAME or NAME=value with plain characters, as the kit's are checked. Not names the
  # scheduler sets, and no credentials: qsub's command line and `qstat -j` show -v values.
  if [[ -n $job_vars ]]; then
    local v name upper vre='^[A-Za-z_][A-Za-z0-9_]*(=[A-Za-z0-9_/.+:-]*)?$' kept=""
    local cre='(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)'
    IFS=, read -ra res <<< "$job_vars"
    for v in ${res[@]+"${res[@]}"}; do
      [[ -n $v ]] || continue                        # a stray comma: no empty item reaches qsub
      name=${v%%=*}
      upper=$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')   # no ${x^^} in bash 3.2
      if [[ ! $v =~ $vre ]]; then
        echo "✗ -v '$v': expected NAME=value with plain characters (letters, digits, _ / . + : -), as the kit passes it to qsub with its own settings"; errs=1
      elif [[ $name == SCC_* ]]; then
        echo "✗ -v $name: names starting with SCC_ are the kit's own"; errs=1
      elif [[ $name == CUDA_VISIBLE_DEVICES ]]; then
        echo "✗ -v CUDA_VISIBLE_DEVICES: never set it; the scheduler assigns the job's GPUs (devices 0..N-1)"; errs=1
      elif [[ $name == NSLOTS || $name == JOB_ID || $name == JOB_NAME || $name == SGE_TASK_ID || $name == TMPDIR ]]; then
        echo "✗ -v $name: the scheduler sets it for each job"; errs=1
      elif [[ $upper =~ $cre ]]; then
        echo "✗ -v $name: looks like a credential, and qsub's command line and 'qstat -j' show -v values; put it in a file only you can read (chmod 600) and have the job read it"; errs=1
      fi
      kept+=${kept:+,}$v
    done
    job_vars=$kept
  fi
  [[ $P == "$PROJECT" ]] || { echo "✗ needs '#\$ -P $PROJECT' (found: '${P:-none}')"; errs=1; }
  if [[ $REQUIRE_BUYIN == 1 && $buyin != 1 ]]; then echo "✗ needs '#\$ -l buyin'"; errs=1; fi
  if [[ -z $hrt ]]; then echo "✗ needs an explicit '#\$ -l h_rt=HH:MM:SS'"; errs=1
  elif [[ -z $hrt_s ]]; then :                                   # unreadable: reported above
  elif (( hrt_s > 720 * 3600 )); then echo "✗ h_rt=$hrt exceeds 720:00:00, the SCC's longest run time"; errs=1
  elif (( hrt_s > $(secs "$MAX_HRT") )); then echo "✗ h_rt=$hrt exceeds $MAX_HRT"; errs=1
  elif (( buyin == 0 && hrt_s > 12 * 3600 )); then
    warn "h_rt=$hrt is over 12:00:00: most buy-in nodes only run other groups' jobs of 12 hours or less, so this job waits for the shared nodes"
  fi
  # numbers are read in base 10 (08 is eight, not a bad octal) and kept small (review E2-15)
  if [[ $slots =~ ^[0-9]{1,4}$ ]]; then slots=$((10#$slots))
  else echo "✗ can't read -pe slots ('$slots')"; errs=1; slots=1; fi
  if [[ $pe == omp ]] && ! (( slots >= 1 && slots <= 28 || slots == 32 || slots == 36 )); then
    echo "✗ -pe omp $slots: the SCC takes 1 to 28, 32 or 36 cores (RCS recommends 1-4, 8, 16, 28 or 36)"; errs=1
  fi

  ntasks=1
  if [[ -n $t ]]; then
    # -t N, -t A-B or -t A-B:STEP, as SGE takes them
    if [[ $t =~ ^([0-9]{1,7})(-([0-9]{1,7})(:([0-9]{1,7}))?)?$ ]]; then
      local ta=$((10#${BASH_REMATCH[1]})) tb=$((10#${BASH_REMATCH[3]:-${BASH_REMATCH[1]}})) ts=$((10#${BASH_REMATCH[5]:-1}))
      if (( ta < 1 || tb < ta || ts < 1 )); then
        echo "✗ -t $t: task IDs start at 1, the range must not run backwards, and the step is at least 1"; errs=1
      else ntasks=$(( (tb - ta) / ts + 1 )); fi
    else echo "✗ can't read -t '$t' (expected N, A-B or A-B:STEP)"; errs=1; fi
    if [[ -z $tc ]]; then echo "✗ array job needs '#\$ -tc N' (max $MAX_TC)"; errs=1
    elif ! [[ $tc =~ ^[0-9]{1,6}$ ]] || (( 10#$tc > MAX_TC || 10#$tc * slots > MAX_CORES )); then
      echo "✗ -tc $tc x $slots cores exceeds limits (tc ≤ $MAX_TC, cores ≤ $MAX_CORES)"; errs=1
    else tc=$((10#$tc)); fi
  fi
  check_gpus
  check_pool
  check_task_lines

  check_sccignore
  build_excludes
  job_includes "$script"
  job_results "$script"
  upload_set
  check_companion_uploaded
  (( errs == 0 )) || die "fix the job script and try again"

  # The SCC-side env is prepared at submit time by scc-env, once per lockfile
  # (same key formula there); jobs get its path as SCC_ENV. ENV_PLAN predicts where it is
  # built (login: prebuilt wheels only; job: something compiles), ENV_MODULES are the
  # job's modules, which a build job loads too.
  ENV_KEY="" ENV_PLAN="" ENV_SUMMARY="" ENV_MODULES=""
  if [[ ${PY_ENV:-auto} != none && -f uv.lock ]]; then
    ENV_KEY=$({ cat uv.lock; cat .python-version 2>/dev/null || true; } | sha256 - | cut -c1-12)
    local plan_line
    plan_line=$("$SCC_PY" -m scc_kit.envplan . 2>/dev/null || true)
    ENV_PLAN=${plan_line%%$'\t'*}
    ENV_SUMMARY=${plan_line#*$'\t'}
    # every `module load|add NAMES` on a line, up to a shell operator or a comment:
    # `module load a && module load b` gives a b, not a && module load b (review E2-14)
    ENV_MODULES=$(grep -E '^[[:space:]]*[^#]' "$script" | sed 's/[[:space:]]#.*//' \
                  | grep -oE '(^|[;&|[:space:]])module[[:space:]]+(load|add)[[:space:]]+[^;&|]*' \
                  | sed -E 's/^[;&|[:space:]]*module[[:space:]]+(load|add)[[:space:]]+//' \
                  | tr -s ' \t' '\n' | grep -vE '^(-|$)' | paste -sd' ' -) || true
  fi

  # ---- summary ----
  echo "──────── $script"
  echo " project $P   buyin $([[ $buyin == 1 ]] && echo yes || echo no)   h_rt $hrt"
  if [[ -n $t ]]; then echo " array $ntasks tasks, at most $tc at once, $slots core(s) each → ≤ $((tc*slots)) cores"
  else echo " single job, $slots core(s)"; fi
  if [[ -n $gpus ]]; then
    local gsel=""
    if [[ -n $gpu_c ]]; then gsel+=", gpu_c ≥ $gpu_c"; fi
    if [[ -n $gpu_type ]]; then gsel+=", type $gpu_type"; fi
    if [[ -n $gpu_mem ]]; then gsel+=", ≥ $gpu_mem each"; fi
    gsel=${gsel#, }; gsel=${gsel:-any GPU}
    local sharedg=${SHARED_GPUS:-2} k=0
    if [[ $gpus =~ ^[1-9][0-9]*$ && $tc =~ ^[0-9]+$ ]]; then
      k=$(( sharedg / gpus )); (( k <= tc )) || k=$tc
    fi
    if [[ -n $t && $gpus =~ ^[1-9][0-9]*$ && $tc =~ ^[0-9]+$ ]]; then
      if (( tc * gpus > sharedg )); then
        echo " GPUs $gpus per task → $((k * gpus)) at once in shared queues, ≤ $((tc * gpus)) with idle buy-in GPUs ($gsel)"
      else echo " GPUs $gpus per task → ≤ $((tc * gpus)) at once ($gsel)"; fi
    elif [[ -n $t ]]; then echo " GPUs $gpus per task ($gsel)"
    else echo " GPUs $gpus ($gsel)$([[ $gpus =~ ^[0-9]+$ ]] && ((gpus > sharedg)) && echo ', idle buy-in nodes only')"; fi
    for line in ${GPU_SNAPSHOT[@]+"${GPU_SNAPSHOT[@]}"}; do echo "$line"; done
  fi
  if [[ -n $job_vars ]]; then echo " environment ${job_vars//,/ } (-v, passed with the kit's own settings)"; fi
  grep -E '^#[[:space:]]*(SUMMARY|EST)' "$script" | sed 's/^#[[:space:]]*/ /' || true
  if [[ -n ${POOL_POINTS:-} ]]; then printf '%s' "$POOL_POINTS"; fi
  if (( ${#ENVS[@]} )); then echo " not uploaded (local Python envs): ${ENVS[*]}"; fi
  if [[ -n $ENV_KEY ]]; then
    echo " python env: uv.lock -> .envs/$ENV_KEY on the SCC (reused if already built; if new, ${ENV_SUMMARY:-the login node decides at submit})"
  fi
  upload_preview
  if [[ -n $RESULTS_BYTES ]]; then
    echo " results expected: ~$(human "$RESULTS_BYTES") on the SCC (SCC-RESULTS)"
  else
    echo " results: no size estimate (add '# SCC-RESULTS: SIZE' to the script, e.g. 2G: submit checks it against remote_dir's quota)"
  fi
  "$SCC_PY" -m scc_kit.jobs expect --script "$script" --hrt "$hrt" --ntasks "$ntasks" --tc "${tc:-1}" \
    --gpus "${gpus:-0}" || true
  return 0
}
