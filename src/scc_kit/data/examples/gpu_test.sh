#!/bin/bash -l
# SUMMARY: GPU access test for project yourproject: 1 GPU (gpu_c >= 6.0); checks CUDA_VISIBLE_DEVICES, nvidia-smi and a CUDA sum of 1..100 (expect 5050); writes results/gpu_test.txt
# EST: <1 min once running, 1 core + 1 GPU (waiting for a free GPU can take longer); single job, so no CHUNK
# EXPECT: 0:05:00
#
# Single job. Tests the shared GPU nodes; to test buy-in GPU access as well, submit a copy
# with '#$ -l buyin' added. If yourproject can't use GPUs at all, qsub refuses the job at
# submit time (typically "no suitable queues"), which answers the question too.
# gpu_c=6.0 accepts every GPU except the old K40m, so the job waits as little as possible.
#
#$ -P yourproject
#$ -N gpu_test
#$ -cwd
#$ -l h_rt=00:20:00
#$ -l gpus=1
#$ -l gpu_c=6.0
#$ -j y
#$ -o logs/$JOB_NAME.$JOB_ID.log

out=results/gpu_test.txt
mkdir -p results
: > "$out"
failed=0
say()  { echo "$*" | tee -a "$out"; }
pass() { say "PASS  $*"; }
fail() { say "FAIL  $*"; failed=1; }

say "gpu_test: job ${JOB_ID:-?} on ${HOSTNAME:-$(hostname)}, $(date '+%F %T')"

# 1. The scheduler assigns GPUs through CUDA_VISIBLE_DEVICES (jobs must not change it).
if [[ -n ${CUDA_VISIBLE_DEVICES:-} ]]; then
  IFS=, read -ra gpu_ids <<< "$CUDA_VISIBLE_DEVICES"
  pass "scheduler assigned ${#gpu_ids[@]} GPU(s): CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES"
else
  gpu_ids=()
  fail "CUDA_VISIBLE_DEVICES is empty: no GPU was assigned to this job"
fi

# 2. The NVIDIA driver works on this node (it may list all of the node's GPUs, not just ours).
if command -v nvidia-smi > /dev/null; then
  if nvidia-smi --query-gpu=index,name,memory.total,driver_version --format=csv 2>&1 | tee -a "$out" \
     && (( ${PIPESTATUS[0]} == 0 )); then
    pass "nvidia-smi runs (the job uses the GPU index(es) in CUDA_VISIBLE_DEVICES)"
  else
    fail "nvidia-smi failed"
  fi
else
  fail "nvidia-smi not found: not a GPU node?"
fi

# 3. CUDA compute: compile a tiny program and sum 1..100 on the GPU.
work=$(mktemp -d "${TMPDIR:-/tmp}/gpu_test.XXXXXX")
trap 'rm -rf "$work"' EXIT
if module load cuda > "$work/module.log" 2>&1 && command -v nvcc > /dev/null; then
  say "nvcc: $(nvcc --version | tail -n 1)"
  cat > "$work/sum.cu" <<'EOF'
#include <cstdio>
#include <cstdlib>
#include <cuda_runtime.h>

__global__ void sum_kernel(int n, unsigned long long *total) {
  int i = blockIdx.x * blockDim.x + threadIdx.x + 1;
  if (i <= n) atomicAdd(total, (unsigned long long)i);
}

static bool ok(cudaError_t e, const char *what) {
  if (e == cudaSuccess) return true;
  std::printf("CUDA error in %s: %s\n", what, cudaGetErrorString(e));
  return false;
}

int main(int argc, char **argv) {
  int expected = argc > 1 ? std::atoi(argv[1]) : 1;
  int count = 0;
  if (!ok(cudaGetDeviceCount(&count), "cudaGetDeviceCount")) return 1;
  std::printf("devices visible to CUDA: %d (assigned: %d)\n", count, expected);
  for (int d = 0; d < count; ++d) {
    cudaDeviceProp p;
    if (!ok(cudaGetDeviceProperties(&p, d), "cudaGetDeviceProperties")) return 1;
    std::printf("device %d: %s, compute capability %d.%d, %.1f GB\n",
                d, p.name, p.major, p.minor, p.totalGlobalMem / 1073741824.0);
  }
  unsigned long long *dev = nullptr, host = 0;
  if (!ok(cudaMalloc(&dev, sizeof host), "cudaMalloc")) return 1;
  if (!ok(cudaMemset(dev, 0, sizeof host), "cudaMemset")) return 1;
  sum_kernel<<<1, 128>>>(100, dev);
  if (!ok(cudaGetLastError(), "kernel launch")) return 1;
  if (!ok(cudaMemcpy(&host, dev, sizeof host, cudaMemcpyDeviceToHost), "cudaMemcpy")) return 1;
  cudaFree(dev);
  std::printf("sum of 1..100 on device 0: %llu (expected 5050)\n", host);
  return (count == expected && host == 5050ULL) ? 0 : 2;
}
EOF
  # -arch=native builds for this node's GPU; older nvcc lacks it, so fall back to the default
  if nvcc -O2 -arch=native -o "$work/sum" "$work/sum.cu" > "$work/nvcc.log" 2>&1 \
     || nvcc -O2 -o "$work/sum" "$work/sum.cu" > "$work/nvcc.log" 2>&1; then
    "$work/sum" "${#gpu_ids[@]}" 2>&1 | tee -a "$out"
    case ${PIPESTATUS[0]} in
      0) pass "CUDA sees exactly the assigned GPU(s) and computed 5050 on it";;
      2) fail "CUDA ran but the device count or the sum was wrong (see above)";;
      *) fail "CUDA program failed (see above)";;
    esac
  else
    tee -a "$out" < "$work/nvcc.log"
    fail "nvcc could not compile the test program (log above)"
  fi
else
  tee -a "$out" < "$work/module.log"
  fail "'module load cuda' did not provide nvcc (try 'module avail cuda' on the SCC)"
fi

if (( failed )); then say "GPU TEST: FAIL"; else say "GPU TEST: PASS"; fi
exit $failed
