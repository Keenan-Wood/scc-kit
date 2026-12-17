# A CPU parameter sweep: many calls of similar length -> an array job.
# Copy to jobs/, point the target at a real function, then: scc new jobs/cpu_sweep.py
from scc_kit import Job

job = Job("cpu_sweep", minutes=12, cores=4, results="100M",   # 30 compressed .npz files and logs
          summary="run_case over 3 phi x 10 seeds",
          description="Sweeps phi at 10 seeds each.\nCompare the final energy across phi in results/sweep/.")
job.map("src/model.py:run_case", phi=[0.1, 0.2, 0.3], seed=range(10),
        out="results/sweep/phi{phi}_s{seed}.npz")
