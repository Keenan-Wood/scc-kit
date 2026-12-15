#!/bin/bash
# Make the scratch project for integration.js: make-project.sh DIR UDD (Windows-side folders, from
# WSL). UDD is the --user-data-dir VS Code is started with: scc.cliPath (the stub) goes into its
# user settings, since a workspace can't set it (scope machine).
set -euo pipefail
dir=${1:?usage: make-project.sh DIR UDD}
udd=${2:?usage: make-project.sh DIR UDD}
here=$(cd "$(dirname "$0")" && pwd)
rm -rf "${dir:?}"; mkdir -p "$dir/jobs" "$dir/.scc" "$dir/src" "$udd/User"
cp "$here/stub-scc" "$dir/stub-scc"; chmod +x "$dir/stub-scc"
printf 'remote_dir = "/projectnb/lab/me/it"\njob_name = "it"\n' > "$dir/scc.toml"
printf '#!/bin/bash -l\n# SUMMARY: test\n' > "$dir/jobs/x.sh"
printf 'print("a module, not a job spec")\n' > "$dir/src/train.py"
now=$(date +%s)
cat > "$dir/.scc/jobs.json" <<JSON
{"jobs": {"555": {"id": "555", "name": "it", "script": "jobs/x.sh", "submitted": $((now - 600)),
  "expected_s": 3600, "start": $((now - 500)), "expected_end": $((now + 3000)), "state": "r", "ntasks": 4,
  "tasks_running": 2, "tasks_queued": 2, "finished_at": null, "fetched_at": null, "tasks": {}}},
 "last_checked": $((now - 60))}
JSON
echo "$((now - 3600))" > "$dir/.scc/watch.heartbeat"
printf '{"scc.cliPath": "%s/stub-scc"}\n' "$dir" > "$udd/User/settings.json"
