# Worker pools and checkpoints

## Worker pools (`kind="pool"`, or `--template pool`)
- Units are listed in `jobs/NAME.units`, one per line: `<where> <kind> <command>`, where `<where>` is `any`, `cpu` or `gpu`. Each array task is a worker that claims the next unfinished unit, so the result doesn't depend on how many tasks start, and a resubmit runs only what's missing.
- `-tc` equals `-t`. BUDGET is each worker's work time: a unit starts only if elapsed time plus its estimate fits. Give every kind an `--est`; add `--est-floor` for heavy-tailed times.
- h_rt ≈ BUDGET + the longest unit + 15 minutes; DEADLINE at least 10 minutes before h_rt. EXPECT = total unit time ÷ workers at once, plus the longest unit.
- Units are independent and run in any order; put GPU work or the longest first. When both CPUs and GPUs can do the work, write a CPU + GPU pair: two scripts with `DEVICE=cpu` and `DEVICE=gpu` sharing one units file (GPU lines from the top, CPU lines from the end).
- Where a GPU block and a CPU single can name the same piece, claim each piece inside the command: `python3 "$SCC_KIT/scc_pool.py" claim DIR KEY` (exit 0: yours, 1: taken), and `release DIR KEY` the pieces not finished. Keys are letters, digits, `.`, `_` and `-`; never pass an unset variable.
- Claims live under `results/.pool/`; never delete or edit them in a job. Before proposing a resubmit, run `scc pool status --units jobs/NAME.units`.
- A worker exits 1 when units failed out (or its own failed and none finished), 3 when a unit stopped at the deadline, else 0.

## Checkpoints
Work that could run past h_rt, or needs more than `limits.max_hrt` in total:
- saves its state atomically (write a temp file, then rename) every few minutes;
- resumes from the saved state when restarted;
- when the time left before `$SCC_DEADLINE` (epoch seconds; pools set it per unit, single and array jobs to h_rt less a margin) is shorter than the next step, saves and exits with the resume status: `raise SystemExit(3)` or `raise scc_kit.Stop()` (the `resume_exit` setting, 3 unless changed).

It shows as "stopped · resubmit", and the user resubmits to continue. Split long work into independent pieces where possible: for example one MCMC chain per task, merged by whichever task finds all of them done, under a `mkdir` lock.

```python
import os, pickle, time
ckpt = "results/run1/state.pkl"
state = pickle.load(open(ckpt, "rb")) if os.path.exists(ckpt) else init_state()
deadline = float(os.environ.get("SCC_DEADLINE", "inf"))
while not state.done:
    if deadline - time.time() < 1.5 * state.step_seconds:
        tmp = ckpt + ".tmp"
        pickle.dump(state, open(tmp, "wb"))
        os.replace(tmp, ckpt)
        raise SystemExit(3)
    state.step()
```
