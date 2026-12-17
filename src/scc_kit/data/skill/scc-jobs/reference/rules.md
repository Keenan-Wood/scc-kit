# Rules for job scripts

`scc new` applies these to generated scripts. Follow them by hand for scripts made from a template (`scc new NAME --template array|single|pool`). Read the current limits first with `scc config`: `project`, `require_buyin`, `limits.max_hrt`, `limits.max_tc`, `limits.max_cores`, `limits.max_gpus`, `limits.shared_gpus`, `limits.max_cores_per_gpu`.

## Required directives (every job)
- `#$ -P <project>`, `#$ -cwd`, and an explicit `#$ -l h_rt=H:MM:SS` no longer than `limits.max_hrt`. Add `#$ -l buyin` if `require_buyin` is true.
- h_rt ≈ 1.5 × the expected time + 15 minutes. The file ends with a newline and has LF line endings.
- `#$ -j y` and `#$ -o logs/$JOB_NAME.$JOB_ID.log` (arrays: `logs/$JOB_NAME.$JOB_ID.$TASK_ID.log`).
- Header lines:
  - `# SUMMARY:` (one line);
  - `# EST:` (how the time was estimated);
  - `# SCC-RESULTS: SIZE` (e.g. `2G`: the total the job leaves on the SCC in results and logs; submit checks it against the quota, [data-and-uploads.md](data-and-uploads.md#results-keep-them-small));
  - `# EXPECT: H:MM:SS` (total wall time from the first task's start to the last task's end, including the waves `-tc` causes; the watcher polls by it);
  - `# DESCRIPTION:` lines (purpose, key parameters, what to look for; one paragraph per line; shown only on the dashboard; no secrets).
- If the run time is unknown, propose a pilot first (a conservative h_rt, or 3:00:00).

## Cores and memory
- Request only the cores the code uses: `#$ -pe omp N` with N from 1 to 28, 32 or 36, and `export OMP_NUM_THREADS=$NSLOTS`. Make sure the code uses no more: the SCC stops jobs that use more processors than they requested.
- `#$ -l mem_per_core=4G` only if the default isn't enough; size it from a finished job (status-and-sizing.md).

## Arrays
- `-tc` ≤ `limits.max_tc`, and `-tc` × cores per task ≤ `limits.max_cores`.
- Each task runs 10 to 60 minutes: CHUNK = ceil(target minutes / minutes per command); array size = ceil(commands / CHUNK). The array must cover every line of the tasks file.
- The template's loop exits 1 if any command failed and 3 if one stopped; keep it.

## The SCC's own limits (whatever the settings say)
- h_rt at most 720:00:00, and 48:00:00 for GPU jobs on shared nodes.
- Without `-l buyin`, an h_rt over 12:00:00 keeps a job off most buy-in nodes, so it waits for the shared ones.
- Never submit many separate small jobs where an array would do.
