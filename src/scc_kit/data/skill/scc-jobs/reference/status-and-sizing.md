# Job status, failures and sizing

## Where to look (all readable without running anything)
In a project whose `remote_dir` is under `/restricted/`, `logs/` and `results/` may hold Confidential data: don't read them there ([data-and-uploads.md](data-and-uploads.md)); `.scc/status.txt` and `.scc/jobs.json` are fine.

- `.scc/status.txt`: the same text as `scc status` (use it when the folder is open in Windows, where `scc` isn't available).
- `.scc/jobs.json`: per job and task: state, exit status, wall time, memory, queue wait, and `why` for failures; per job, `usage` and `advice`.
- `logs/NAME.JOBID.TASK.log` (single jobs: `NAME.JOBID.log`), and `.scc/watch.log`, `.scc/tasks.log`, `.scc/submissions.log`.
- `results/`: outputs, `results/.runs/NAME/` (return values), `results/.pool/` (pool claims; read only).

## States
- **ok / failed**: the task's exit status. Failed also covers a killed task: `why` says whether h_rt was reached, memory ran out, or a signal stopped it.
- **stopped · resubmit**: the resume status (3): the work saved its state, and the user resubmits to continue.
- **Eqw**: an error state in the queue; the user deletes or fixes the job. If a job looks obsolete, give the user its ID.

## Sizing the next job from finished ones
Use what a finished job of the same kind used, and say which numbers you based it on:
- h_rt from the longest task: 1.5 × it + 15 minutes;
- cores from `cpu / wall` (how many cores were actually busy);
- memory from the peak (`vmem`, `rss`, in bytes) against the request. In `usage`, `mem_peak` is the one the kit uses: `vmem` for CPU jobs, `rss` (the largest process) for GPU jobs, whose virtual size counts CUDA's reserved address space and memory-mapped model files. A GPU job of several processes uses more than `rss`;
- the `advice` list (h_rt reached, unused cores, memory near the request) is the kit's own reading of the same numbers.

## The cluster snapshot
The `SCC:` line of `.scc/status.txt` (and `scc doctor`) gives the user's real limits and the free shared GPUs from the last snapshot, and `scc preview` says which GPU models match a request. Use them for `-tc`, GPU counts and `gpu_c`. If the snapshot is old or missing, ask the user to run `scc cluster`.
