#!/bin/bash -l
# SUMMARY: Network and build test for batch nodes: can a job download Python packages (PyPI), Python itself (GitHub) and compile C? Writes results/net_test.txt
# EST: <1 min once running, 1 core; single job, so no CHUNK
# EXPECT: 0:05:00
#
# Single job on an ordinary shared CPU node, where the kit would build Python envs that need
# compiling. It checks, as PASS or FAIL in results/net_test.txt:
#   1. HTTPS to pypi.org, files.pythonhosted.org and github.com (directly, unless the node
#      itself sets http_proxy/https_proxy, which the job reports);
#   2. a real package download with pip (index on pypi.org, file on files.pythonhosted.org);
#   3. a real GitHub release download (the host uv downloads Python from);
#   4. a C compiler on the node, by compiling and running a small program (expect 5050);
# and it reports whether the scheduler confines the job to its requested cores.
# Nothing is installed; everything is written to the job's $TMPDIR and removed with it.
#
#$ -P yourproject
#$ -N net_test
#$ -cwd
#$ -l h_rt=00:15:00
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.log

out=results/net_test.txt
mkdir -p results
: > "$out"
failed=0
say()  { echo "$*" | tee -a "$out"; }
pass() { say "PASS  $*"; }
fail() { say "FAIL  $*"; failed=1; }

work=$(mktemp -d "${TMPDIR:-/tmp}/net_test.XXXXXX")
trap 'rm -rf "$work"' EXIT

say "net_test: job ${JOB_ID:-?} on ${HOSTNAME:-$(hostname)} (queue ${QUEUE:-?}), $(date '+%F %T')"

# Cores: does the scheduler confine the job to the cores it requested? (The kit pins tasks to
# these if so; otherwise to the node's idlest NSLOTS cores.)
allowed=$(sed -nE 's/^Cpus_allowed_list:[[:space:]]*//p' /proc/self/status)
ncpu=$(python3 -c 'import os; print(len(os.sched_getaffinity(0)))' 2>/dev/null || echo ?)
say "      cores: NSLOTS=${NSLOTS:-1}, this job may run on $ncpu of $(nproc --all) (Cpus_allowed_list $allowed)$( [[ $ncpu == "${NSLOTS:-1}" ]] && echo ': confined by the scheduler' || echo ': not confined')"

# 0. Proxy settings the job sees (curl, pip and uv use these; VSCODE_PROXY_URI is not one).
proxies=$(env | grep -iE '^(https?|all|no)_proxy=' | sort)
if [[ -n $proxies ]]; then
  say "      proxy settings in the job's environment:"
  while IFS= read -r line; do say "        $line"; done <<< "$proxies"
else
  say "      no proxy settings: connections below are direct"
fi

# 1. HTTPS to each host. Any HTTP status means the host was reached; 000 means it wasn't.
for url in https://pypi.org/simple/pip/ https://files.pythonhosted.org/ https://github.com/; do
  r=$(curl -sS -o /dev/null --max-time 30 -w '%{http_code} %{remote_ip} %{time_total}s' "$url" 2>"$work/curl.err")
  code=${r%% *}
  if [[ -n $code && $code != 000 ]]; then
    pass "reached $url (HTTP $r)"
  else
    fail "could not reach $url: $(tr -s '[:space:]' ' ' < "$work/curl.err")"
  fi
done

# 2. A real package download, the way an env build gets its files.
if module load python3 > "$work/module.log" 2>&1; then
  if python3 -m pip download --no-deps --no-cache-dir --disable-pip-version-check -q -d "$work/pkgs" six==1.16.0 > "$work/pip.log" 2>&1 && ls "$work/pkgs"/six-1.16.0* > /dev/null 2>&1; then
    pass "pip downloaded $(basename "$(find "$work/pkgs" -maxdepth 1 -name 'six-1.16.0*' -print -quit)") from PyPI"
  else
    tee -a "$out" < "$work/pip.log"
    fail "pip could not download a package from PyPI (log above)"
  fi
else
  tee -a "$out" < "$work/module.log"
  fail "'module load python3' failed, so pip couldn't be tried"
fi

# 3. A real GitHub release download (uv fetches its managed Pythons from GitHub releases).
asset=https://github.com/astral-sh/uv/releases/latest/download/uv-installer.sh
r=$(curl -sSL -o "$work/uv-installer.sh" --max-time 60 -w '%{http_code} %{url_effective}' "$asset" 2>"$work/curl.err")
if [[ ${r%% *} == 200 ]] && head -c 2 "$work/uv-installer.sh" | grep -q '#!'; then
  pass "downloaded a GitHub release file ($(wc -c < "$work/uv-installer.sh") bytes, served by $(echo "${r#* }" | cut -d/ -f3))"
else
  fail "could not download $asset (HTTP ${r%% *}): $(tr -s '[:space:]' ' ' < "$work/curl.err")"
fi

# 4. A C compiler on the node, without loading a module (as a build job would start).
if command -v gcc > /dev/null; then
  say "      $(gcc --version | head -1); make: $(command -v make || echo 'not found')"
  cat > "$work/sum.c" << 'EOF'
#include <stdio.h>
int main(void) {
    int s = 0;
    char buf[16];
    for (int i = 1; i <= 100; i++) s += i;
    snprintf(buf, sizeof buf, "%d", s);
    puts(buf);
    return s == 5050 ? 0 : 1;
}
EOF
  if gcc -O2 -o "$work/sum" "$work/sum.c" > "$work/gcc.log" 2>&1; then
    result=$("$work/sum")
    if [[ $result == 5050 ]]; then pass "gcc compiled and ran a C program (sum 1..100 = $result)"
    else fail "the compiled program printed '$result', expected 5050"; fi
  else
    tee -a "$out" < "$work/gcc.log"
    fail "gcc could not compile the test program (log above)"
  fi
else
  fail "no gcc on this node without a module (try 'module avail gcc' on the SCC)"
fi

if (( failed )); then say "NET TEST: FAIL"; else say "NET TEST: PASS"; fi
exit $failed
