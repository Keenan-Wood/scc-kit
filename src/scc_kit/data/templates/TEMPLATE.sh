#!/bin/bash -l
# SUMMARY: <what this run does, for the confirmation screen>
# EST: <N commands x ~M min each; CHUNK=K -> ~K*M min per array task>
# EXPECT: <total wall time H:MM:SS from first task start to last task end, e.g. 1:30:00>
# DESCRIPTION:
## SCC-INCLUDE: data/run3/ data/calib.csv   # inputs in .sccignore this job reads (delete one # to enable)
## SCC-RESULTS: 2G   # the total this job leaves on the SCC (results/, logs/), checked against the quota at submit (delete one # and set it)
#
# DESCRIPTION lines (optional, any number, one paragraph each) are shown only on the job
# dashboard ("SCC: dashboard"): purpose, parameters, what to look for in the results.
#
# Array job that runs the commands in jobs/MyJob.tasks (one shell command per
# line), CHUNK commands per array task so each task runs >= 10 min.
#   array size = ceil(number of commands / CHUNK)
#
#$ -P yourproject
#$ -l buyin
#$ -N MyJob
#$ -t 1-10
#$ -tc 8
#$ -l h_rt=01:00:00
#$ -cwd
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.$TASK_ID.log
# Uncomment for multithreaded tasks / more memory:
##$ -pe omp 4
##$ -l mem_per_core=4G
# GPU work only (the code must use the GPU): whole GPUs per task, -tc x GPUs ≤ MAX_GPUS,
# ≤ 8 cores per GPU; never set CUDA_VISIBLE_DEVICES (the scheduler does; use devices 0..N-1).
# Only SHARED_GPUS (2) GPUs per user run at once in the shared queues: plan EXPECT for that.
##$ -l gpus=1
##$ -l gpu_c=7.0      # minimum compute capability (preferred over gpu_type); see `qgpus -v` on the SCC

TASKS=jobs/MyJob.tasks
CHUNK=5

module load python3   # adjust: the modules your code needs

# Python env, prepared at submit time from uv.lock (scc-env) and shared by all jobs
# with the same lockfile; nothing is built here. Tasks just call `python` (not `uv run`).
if [[ -n ${SCC_ENV:-} ]]; then
  [[ -f $SCC_ENV/.complete ]] || { echo "Python env $SCC_ENV isn't built (its build job failed: logs/scc_env.*.log); submit again"; exit 1; }
  export VIRTUAL_ENV=$SCC_ENV PATH=$SCC_ENV/bin:$PATH
  touch "$SCC_ENV/.last_used"             # keeps the env from being pruned
fi

export OMP_NUM_THREADS=${NSLOTS:-1}
# SCC_DEADLINE: when work that checkpoints must have saved and stopped: this job's h_rt from
# now, less 10 minutes (Python: scc_kit.deadline_left(); README "Checkpoints")
hrt=$(sed -nE 's/^#\$ .*h_rt=([0-9]*):([0-9]*):([0-9]*).*/\1 \2 \3/p' "$0" | awk 'NR == 1')
if [[ -n $hrt ]]; then
  read -r h m s <<< "$hrt"
  export SCC_DEADLINE=$(( $(date +%s) + 10#${h:-0} * 3600 + 10#${m:-0} * 60 + 10#${s:-0} - 600 ))
fi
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

