# GPU training runs: one GPU each, compute capability 7.0 or newer. Several GPU units make a
# worker pool; only a few GPUs per user run at once in the shared queues (`scc config`).
# Training longer than the time limit should checkpoint and stop in time (see the skill's
# reference/pools-and-checkpoints.md). Copy to jobs/, point the target at a real function,
# then: scc new jobs/gpu_train.py
from scc_kit import Job

job = Job("gpu_train", minutes=120, gpus=1, gpu_c="7.0", cores=4, results="4G",   # final weights, metrics
          summary="train 4 seeds of the model on one GPU each",
          description="Trains with seeds 0-3.\nCompare validation loss in results/train/.")
job.map("src/train.py:train", seed=range(4), out="results/train/seed{seed}")
