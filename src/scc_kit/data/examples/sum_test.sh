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

grep -vE '^[[:space:]]*(#|$)' "$TASKS" | while IFS= read -r cmd; do
  echo "=== $cmd"
  t0=$(date +%s)
  bash -c "$cmd" < /dev/null
  echo "=== exit $? after $(( $(date +%s) - t0 )) s"
done
