#!/bin/bash -l
# SUMMARY: <what this run does, for the confirmation screen>
# EST: <expected wall time and cores, e.g. ~6 h on 8 cores>
# EXPECT: <expected wall time H:MM:SS, e.g. 6:00:00>
# DESCRIPTION:
## SCC-INCLUDE: data/run3/ data/calib.csv   # inputs in .sccignore this job reads (delete one # to enable)
## SCC-RESULTS: 2G   # the total this job leaves on the SCC (results/, logs/), checked against the quota at submit (delete one # and set it)
#
# DESCRIPTION lines (optional, any number, one paragraph each) are shown only on the job
# dashboard ("SCC: dashboard"): purpose, parameters, what to look for in the results.
#
# Single (non-array) job, for work that can't be split into independent pieces.
# Set h_rt to about 1.5 x the expected time plus 15 min, 12:00:00 at most
# (or raise limits.max_hrt with scc config set after checking your buy-in group's limits).
#
#$ -P yourproject
#$ -l buyin
#$ -N MyJob
#$ -cwd
#$ -l h_rt=02:00:00
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.log
# Uncomment for multithreaded work / more memory:
##$ -pe omp 8
##$ -l mem_per_core=4G
# GPU work only (the code must use the GPU): whole GPUs, ≤ MAX_GPUS, ≤ 8 cores per GPU;
# never set CUDA_VISIBLE_DEVICES (the scheduler does; use devices 0..N-1). More than
# SHARED_GPUS (2) GPUs can only run on idle buy-in nodes, and may wait a long time.
##$ -l gpus=1
##$ -l gpu_c=7.0      # minimum compute capability (preferred over gpu_type); see `qgpus -v` on the SCC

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
echo "job $JOB_ID on $HOSTNAME with ${NSLOTS:-1} core(s), started $(date)"

python run_case.py --out results/NAME.npz
rc=$?

echo "finished $(date) with exit $rc"
exit $rc

