# GPU jobs

- Request GPUs only when the code uses them, in whole GPUs: `-l gpus=N` (spec: `gpus=N`), N ≤ `limits.max_gpus`. Arrays: `-tc` × GPUs per task ≤ `limits.max_gpus`.
- At most `limits.shared_gpus` GPUs per user run at once in the shared queues (check with `scc config`). Base EXPECT and budgets on ⌊shared GPUs / GPUs per task⌋ tasks at a time; a higher `-tc` is fine, for idle buy-in GPUs. A job that needs more GPUs than the shared limit runs only on idle buy-in nodes: tell the user before writing one.
- Ask for a minimum compute capability, `-l gpu_c=X.Y` (spec: `gpu_c="7.0"`), the lowest the code supports. Require a model (`-l gpu_type=A100`, spec: `gpu_type="A100"`; without a memory suffix: A100, not A100-80G) only when nothing else will do. `-l gpu_memory=40G` (spec: `gpu_memory="40G"`) only if needed.
- At most `limits.max_cores_per_gpu` cores per GPU.
- Never set `CUDA_VISIBLE_DEVICES`: the scheduler sets it, and the code sees its GPUs as devices 0..N-1.
- GPUs run in exclusive mode for jobs; `#$ -v COMPUTE_MODE=Default` (BU's option) runs them in default mode, only if the code needs it. `-v` values: plain characters; no `SCC_` names, `CUDA_VISIBLE_DEVICES` or names the scheduler sets; never a key or token (qsub's command line and `qstat -j` show them): a job reads a key from a file only the user can read.
- Peak memory in `usage` is the largest process's for GPU jobs (status-and-sizing.md).
- GPU jobs on shared nodes run at most 48 hours, and a GPU left idle for a long time (about 2 hours) gets the job stopped. Checkpoint long training (pools-and-checkpoints.md).
- uv's CUDA wheels (torch) bring their own runtime: `module load cuda` only for nvcc or toolkit libraries.
- Several GPU units: a worker pool, GPU work first. If the run time is unknown, propose a short pilot.
- `scc new --example gpu_test` is a working GPU check. The preview lists which GPU models match a request, from the last cluster snapshot (status-and-sizing.md).
