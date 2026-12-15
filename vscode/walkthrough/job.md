# Make and submit a job

**New Job** asks what each call runs (a Python function of the project, a command with `{placeholders}`, or one command), the values of its parameters, roughly how long a call takes, and the cores or GPUs. It writes a spec, `jobs/NAME.py`, and the job script `jobs/NAME.sh`, choosing the job type, array size, time limit and the rest by the kit's rules.

```python
from scc_kit import Job
job = Job("phi_sweep", minutes=12, cores=4)
job.map("src/model.py:run_case", phi=[0.1, 0.2, 0.3], seed=range(10))
```

To change it, edit the spec and run `scc new jobs/NAME.py` again. Don't know how long a call takes? Answer *unknown* and the wizard makes a short pilot job; afterwards `scc new jobs/NAME.py --from-pilot` sizes the real job.

**Submit** with the script (or spec) open: **Ctrl+Alt+S**, or the cloud button in the editor title. A check runs first, then a picker shows what will be requested. The status bar follows the job; results come back to `results/` by themselves.
