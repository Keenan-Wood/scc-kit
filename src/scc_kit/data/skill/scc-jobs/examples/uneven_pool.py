# Calls whose times vary a lot (most ~10 min, some up to 90) -> a worker pool: each task
# claims the next unfinished call, and a resubmit runs only what's missing.
# Copy to jobs/, point the target at a real function, then: scc new jobs/uneven_pool.py
from scc_kit import Job

job = Job("uneven_pool", minutes=10, max_minutes=90, cores=2, results="50M",   # 40 small JSON fits
          summary="fit 40 datasets (uneven times)",
          description="Fits each dataset; big ones take up to 90 minutes.\nResults in results/fits/.")
job.calls("src/fit.py:fit_dataset",
          [{"name": f"set{i:02d}", "out": f"results/fits/set{i:02d}.json"} for i in range(40)])
