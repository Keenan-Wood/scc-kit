#!/bin/bash -l
# SUMMARY: Test of the worker pool ($SCC_KIT/scc_pool.py): 2 CPU workers share jobs/pool_test.units (12 short units and one checkpointing unit); expect "1 stopped · resubmit", then all done after a resubmit
# EST: the checkpointing unit runs until the 3-min DEADLINE on one worker while the other takes 20-s units until its 3-min BUDGET (~8 of 12); a resubmit finishes both in ~2.5 min
# EXPECT: 0:05:00
# DESCRIPTION: Smoke test of the kit's worker pool. Two workers claim units of jobs/pool_test.units: whichever is free takes the next unit, each unit runs exactly once, and a worker stops claiming when its 3-min BUDGET is used up.
# DESCRIPTION: The checkpointing unit counts to 30 in 10-s steps and saves the count; at the 3-min DEADLINE it saves and exits 3, so its task shows as "stopped · resubmit". Submit the job again: it skips the finished units, runs the short units left over, and continues the count from where it stopped.
# DESCRIPTION: Look at results/pool_test/ (unit_01..12.txt, ckpt, and ckpt_done.txt after the resubmit), the "=== start/exit" lines in the logs, and scc pool status --units jobs/pool_test.units after fetching.
#
# Worker pool (see jobs/TEMPLATE_pool.sh): every array task is a worker; claims are kept in
# results/.pool/pool_test/ on the SCC, so a resubmit runs only what is missing.
#
#$ -P yourproject
#$ -N pool_test
#$ -t 1-2
#$ -tc 2
#$ -l h_rt=00:15:00
#$ -cwd
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.$TASK_ID.log

UNITS=jobs/pool_test.units
DEVICE=cpu
BUDGET=0:03       # H:MM of work per worker: leaves some short units for the resubmit
DEADLINE=0:03     # short on purpose, so the checkpointing unit stops part-way
EST="ckpt=1 short=0.5"

module load python3

echo "worker $SGE_TASK_ID on $HOSTNAME, $(date)"
mkdir -p results/pool_test
python3 "$SCC_KIT/scc_pool.py" run --units "$UNITS" --device "$DEVICE" \
  --budget "$BUDGET" --deadline "$DEADLINE" --est "$EST" < /dev/null
rc=$?
echo "worker $SGE_TASK_ID: exit $rc, $(date)"
exit $rc
