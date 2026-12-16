#!/bin/bash -l
# SUMMARY: Fetch-path test: 3 array tasks write txt/csv/gz/json/npy/npz/png/pdf/5MB-binary/empty/nested/odd-name files + sha256 manifest to results/fetch_test/
# EST: 3 commands x <1 min (+ ~2-3 min one-time venv build); CHUNK=1 -> ~1-4 min per task (deliberately under 10 min: test job)
# EXPECT: 0:05:00
#
# Array job that runs the commands in jobs/fetch_test.tasks (one shell command per
# line), CHUNK commands per array task. After "SCC: fetch results", verify locally with
#   jobs/fetch_test_files/.venv/bin/python jobs/fetch_test_files/verify_fetch.py
#
#$ -P yourproject
#$ -N fetch_test
#$ -t 1-3
#$ -tc 3
#$ -l h_rt=00:20:00
#$ -cwd
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.$TASK_ID.log

TASKS=jobs/fetch_test.tasks
CHUNK=1

module load python3

# Build the SCC-side venv once (jobs/fetch_test_files/.venv is never uploaded); lock so tasks don't race
(
  flock 9
  if [ ! -x jobs/fetch_test_files/.venv/bin/python ]; then
    echo "building jobs/fetch_test_files/.venv on $HOSTNAME"
    python3 -m venv jobs/fetch_test_files/.venv && jobs/fetch_test_files/.venv/bin/pip install -q -r jobs/fetch_test_files/requirements.txt \
      || { rm -rf jobs/fetch_test_files/.venv; exit 1; }
  fi
) 9>jobs/fetch_test_files/.venv.lock || { echo "venv build failed"; exit 1; }

export OMP_NUM_THREADS=${NSLOTS:-1}
N=$(grep -cvE '^[[:space:]]*(#|$)' "$TASKS")
start=$(( (SGE_TASK_ID - 1) * CHUNK + 1 ))
end=$(( start + CHUNK - 1 )); (( end > N )) && end=$N
echo "array task $SGE_TASK_ID on $HOSTNAME: commands $start-$end of $N"

fail=0 stopped=0
while IFS= read -r cmd; do
  echo "=== start $cmd"
  t0=$(date +%s)
  bash -c "$cmd" < /dev/null
  rc=$?
  echo "=== exit $rc after $(( $(date +%s) - t0 )) s | $cmd"
  if (( rc != 0 && rc == ${SCC_RESUME_EXIT:-3} )); then stopped=1; elif (( rc != 0 )); then fail=1; fi
done < <(grep -vE '^[[:space:]]*(#|$)' "$TASKS" | sed -n "${start},${end}p")
# the task's exit status is what qacct, the status bar and the dashboard report:
# 1 if any command failed, 3 (resume_exit) if one stopped to be resubmitted, else 0
(( fail )) && exit 1
(( stopped )) && exit "${SCC_RESUME_EXIT:-3}"
exit 0
