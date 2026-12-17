#!/bin/bash -l
# SUMMARY: <what this pool runs, for the confirmation screen>
# EST: <N units x ~M min each on this device; W workers at once -> ~T h; BUDGET per worker>
# EXPECT: <total wall time H:MM:SS, first worker start to last worker end, e.g. 4:30:00>
# DESCRIPTION:
## SCC-INCLUDE: data/run3/ data/calib.csv   # inputs in .sccignore this job reads (delete one # to enable)
## SCC-RESULTS: 2G   # the total this job leaves on the SCC (results/, logs/), checked against the quota at submit (delete one # and set it)
#
# DESCRIPTION lines (optional, any number, one paragraph each) are shown only on the job
# dashboard ("SCC: dashboard"): purpose, parameters, what to look for in the results.
#
# Worker pool ($SCC_KIT/scc_pool.py; README "Worker pools and checkpoints"). Each array task is
# a worker: it claims the next unfinished unit of $UNITS that suits $DEVICE (cpu/gpu lines and
# any), runs it, and repeats while elapsed + the unit's estimate fits in BUDGET. Claims are
# kept in results/.pool/<units name>/, so resubmitting this script runs only what is missing.
# - CPU and GPU together: copy this script twice with the same UNITS, one with DEVICE=cpu and
#   one with DEVICE=gpu and the GPU lines below, and submit both.
# - -tc = -t, so all workers start together. GPU pools: only SHARED_GPUS (2) GPUs per user run
#   at once in the shared queues, so base EXPECT on that many workers; extra tasks only add
#   speed on idle buy-in GPUs, and exit at once if nothing is left.
# - h_rt: about BUDGET + the longest unit + 15 min, at most MAX_HRT. DEADLINE (at least 10 min
#   before h_rt) reaches each unit as SCC_DEADLINE: units that checkpoint save and exit 3 by
#   then, and the task shows as "stopped · resubmit".
#
#$ -P yourproject
#$ -l buyin
#$ -N MyJob
#$ -t 1-8
#$ -tc 8
#$ -pe omp 4
#$ -l h_rt=06:00:00
#$ -cwd
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.$TASK_ID.log
# More memory:
##$ -l mem_per_core=4G
# GPU workers only (the units must use the GPU): whole GPUs per task, -tc x GPUs ≤ MAX_GPUS,
# ≤ 8 cores per GPU; never set CUDA_VISIBLE_DEVICES (the scheduler does; use devices 0..N-1).
##$ -l gpus=1
##$ -l gpu_c=7.0      # minimum compute capability (preferred over gpu_type); see `qgpus -v` on the SCC

UNITS=jobs/MyJob.units
DEVICE=cpu        # cpu or gpu: which units this array takes (its own lines and the any lines)
BUDGET=4:00       # H:MM of work per worker: a unit starts only if elapsed + estimate fits
DEADLINE=5:30     # H:MM after the worker starts: units that checkpoint save and exit 3 by then
EST="block=60 case=20"   # minutes per unit of each kind, until a worker has timed one

module load python3   # adjust: the modules your code needs

# Python env, prepared at submit time from uv.lock (scc-env) and shared by all jobs
# with the same lockfile; nothing is built here. Tasks just call `python` (not `uv run`).
if [[ -n ${SCC_ENV:-} ]]; then
  [[ -f $SCC_ENV/.complete ]] || { echo "Python env $SCC_ENV isn't built (its build job failed: logs/scc_env.*.log); submit again"; exit 1; }
  export VIRTUAL_ENV=$SCC_ENV PATH=$SCC_ENV/bin:$PATH
  touch "$SCC_ENV/.last_used"             # keeps the env from being pruned
fi

# Use no more than the NSLOTS cores requested. Some frameworks size their thread pools from
# the cores a process may run on and ignore OMP_NUM_THREADS (JAX/XLA; some PyTorch ops), so
# the worker and its units are pinned to NSLOTS cores: the ones the scheduler gave the job, or
# the idlest NSLOTS of the node.
NSLOTS=${NSLOTS:-1}
export NSLOTS OMP_NUM_THREADS=$NSLOTS MPLBACKEND=Agg
CORES=$(python3 -c '
import os, time
a = sorted(os.sched_getaffinity(0))
n = int(os.environ["NSLOTS"])
if len(a) > n:
    # not confined to its own cores by the scheduler: take the n idlest (over 0.5 s), task
    # number breaking ties, rather than fixed offsets other jobs on the node would share
    def idle():
        d = {}
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("cpu") and line[3].isdigit():
                    x = line.split()
                    d[int(x[0][3:])] = int(x[4]) + int(x[5])
        return d
    try:
        s = idle(); time.sleep(0.5); e = idle()
    except OSError:
        s = e = {}
    t = os.environ.get("SGE_TASK_ID", "")   # "undefined" in a single (non-array) job
    o = ((int(t) if t.isdigit() else 1) - 1) * n % len(a)
    d = {c: e.get(c, 0) - s.get(c, 0) for c in a}
    q = max(list(d.values()) + [1])
    # cores at least 90% as idle as the idlest count as equally idle, so tasks that start
    # together pick different ones by task number instead of the same few (review R2-2)
    b = {c: 10 if d[c] >= 0.9 * q else int(10 * d[c] / q) for c in a}
    a = sorted(sorted(a, key=lambda c: (-b[c], (c - o) % len(a)))[:n])
print(",".join(map(str, a)))
')
[[ -n $CORES ]] || { echo "could not choose cores"; exit 1; }
echo "worker $SGE_TASK_ID ($DEVICE) on $HOSTNAME: cores $CORES of $(nproc --all), CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-}, $(date)"

# GPU preflight: a task placed without a usable GPU would fail every unit it claims and use up
# their attempts; exit before claiming anything. Swap in the framework's own check if it has
# one, e.g.  python -c 'import torch; assert torch.cuda.is_available()'
if [[ $DEVICE == gpu ]] && ! nvidia-smi -L > /dev/null 2>&1; then
  echo "no usable GPU on $HOSTNAME (assigned: ${CUDA_VISIBLE_DEVICES:-none}): exiting without claiming units"
  exit 1
fi

taskset -c "$CORES" python3 "$SCC_KIT/scc_pool.py" run --units "$UNITS" --device "$DEVICE" \
  --budget "$BUDGET" --deadline "$DEADLINE" --est "$EST" < /dev/null
rc=$?   # 0: done (or nothing left for this worker); 3: a unit stopped at DEADLINE, resubmit
echo "worker $SGE_TASK_ID: exit $rc, $(date)"
exit $rc

