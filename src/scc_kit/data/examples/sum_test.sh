#!/bin/bash -l
# SUMMARY: Smoke test of the SCC setup: sum the integers 1..100 (expect 5050) and write results/sum_test.txt
# EST: 1 command x <1 min; single job (not an array), so no CHUNK
#
# Single (non-array) job that runs the commands in jobs/sum_test.tasks in order.
#
#$ -P yourproject
#$ -N sum_test
#$ -l h_rt=00:10:00
#$ -cwd
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.log

TASKS=jobs/sum_test.tasks

echo "job $JOB_ID on $HOSTNAME in $PWD"

fail=0 stopped=0
while IFS= read -r cmd; do
  echo "=== start $cmd"
  t0=$(date +%s)
  bash -c "$cmd" < /dev/null
  rc=$?
  echo "=== exit $rc after $(( $(date +%s) - t0 )) s | $cmd"
  if (( rc != 0 && rc == ${SCC_RESUME_EXIT:-3} )); then stopped=1; elif (( rc != 0 )); then fail=1; fi
done < <(grep -vE '^[[:space:]]*(#|$)' "$TASKS")
# the task's exit status is what qacct, the status bar and the dashboard report:
# 1 if any command failed, 3 (resume_exit) if one stopped to be resubmitted, else 0
(( fail )) && exit 1
(( stopped )) && exit "${SCC_RESUME_EXIT:-3}"
exit 0
