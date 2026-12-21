# scc-kit: BU SCC batch jobs from WSL, Linux, macOS (preview) and VS Code

`scc-kit` gives you the `scc` command, and a VS Code extension (**SCC Jobs**) as its front end. With them you can:
- make job scripts, from a Python function, a command, or a template;
- check them against your lab's limits;
- copy the project to the SCC and submit;
- follow the jobs in VS Code's status bar;
- get the results back.

Each job is checked first, and nothing is uploaded or submitted until you confirm it. Claude Code can prepare jobs for you; the kit denies it the commands that submit or contact the SCC, and blocks them with a hook (see [Claude Code](#claude-code) for what that does and doesn't guarantee).

scc-kit is an independent tool: it isn't made, supported or endorsed by Boston University or BU Research Computing Services. It follows their published rules for the SCC; for anything about the cluster itself (accounts, projects, quotas, software, policies), see [Help from BU Research Computing](#help-from-bu-research-computing).

- [Install (once per computer)](#install-once-per-computer)
- [Set up a project](#set-up-a-project)
- [Daily use](#daily-use)
- [Making jobs](#making-jobs)
- [Configuration](#configuration)
- [Commands](#commands)
- [Job types and rules](#job-types-and-rules), [GPU jobs](#gpu-jobs), [Worker pools and checkpoints](#worker-pools-and-checkpoints)
- [Data on the SCC](#data-on-the-scc), [Uploads](#uploads-and-sccignore), [Python environments](#python-environments)
- [Following jobs](#following-jobs), [After sleep or a restart](#after-sleep-or-a-restart), [Cancelling](#cancelling-a-job)
- [Claude Code](#claude-code), [Upgrading](#upgrading), [Migrating from scc-install](#migrating-from-scc-install)
- [Help from BU Research Computing](#help-from-bu-research-computing), [Developing the kit](#developing-the-kit), [License](#license)

## Install (once per computer)

The kit runs in a Unix shell: on Windows inside **WSL** (Ubuntu on Windows), on a **Linux** computer directly, or on a **Mac** (a preview: tested in CI, and being tried on real Macs). It needs `ssh`, rsync 3 and a single SSH session that every command shares.

### Windows (WSL)

Git Bash and Windows OpenSSH don't work, and neither does a Windows Python: everything below runs in a WSL terminal.

1. **Tools:**
   ```bash
   sudo apt install openssh-client rsync
   curl -LsSf https://astral.sh/uv/install.sh | sh        # uv; open a new terminal afterwards
   ```
2. **SSH** and 3. **the scc command:** as in [Then, everywhere](#then-everywhere) below, in WSL. `scc extension install` installs the extension into Windows VS Code.

**Opening projects.** Either way works:
- **Through WSL** (**WSL: Reopen Folder in WSL**). This is recommended.
- **In Windows.** The extension then runs `scc` through `wsl.exe`. It also starts a small keepalive, so WSL doesn't stop, and take the SSH session and the watcher with it, when no WSL window is open.
- In either case, keep the project on a Windows drive or in WSL as you prefer. A cloud-synced folder (Dropbox, OneDrive) is fine for Public and Internal data, but not for a `/restricted/` project: its fetched results are Confidential too ([Data on the SCC](#data-on-the-scc)).

### Linux

1. **Tools,** with your distribution's package manager (`scc doctor` names the right command later):

   | Distribution | Command |
   |---|---|
   | Debian, Ubuntu | `sudo apt install openssh-client rsync` |
   | Fedora, RHEL | `sudo dnf install openssh-clients rsync` |
   | Arch | `sudo pacman -S openssh rsync` |
   | openSUSE | `sudo zypper install openssh rsync` |

   Then uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`, and **open a new terminal**, so `~/.local/bin` is on PATH.
2. **SSH** and 3. **the scc command:** as below.
- **VS Code** from Microsoft's `.deb` or `.rpm`, or the Snap. The Flatpak is sandboxed: the extension would get the sandbox's `bash`, `ssh` and `rsync` instead of yours.
- **If VS Code says `scc` isn't installed,** set **`scc.cliPath`** to `~/.local/bin/scc` (written out as `/home/you/.local/bin/scc`). This happens when your `~/.bash_profile` doesn't read `~/.profile`, where uv's installer puts `~/.local/bin`.
- **Remote windows:** the extension stays quiet in Remote-SSH, Dev Container and Codespaces windows. `scc` runs on the computer in front of you, which keeps the SSH session to the SCC; install the kit there, not on a machine you reach through VS Code.

### macOS (preview)

macOS 15 and later on Apple Silicon is tested in CI; Intel Macs should work but aren't tested. `scc doctor` checks the setup, and problems are welcome as [GitHub issues](https://github.com/Keenan-Wood/scc-kit/issues).

1. **Tools:** [Homebrew](https://brew.sh) first (it also installs Apple's command line tools), then:
   ```bash
   brew install rsync                                     # rsync 3: Apple's own can't do what the kit needs
   curl -LsSf https://astral.sh/uv/install.sh | sh        # uv; open a new terminal afterwards
   ```
   The kit finds Homebrew's rsync even where Apple's comes first on PATH, and refuses Apple's with this hint. To use another rsync 3: `scc config set --user tools.rsync /path/to/rsync`.
2. **SSH** and 3. **the scc command:** as below. macOS's own `ssh` and `bash` (3.2) are fine.
- **`scc extension install`** uses VS Code's `code` command, which the kit also finds inside VS Code's app. If it doesn't, run **Shell Command: Install 'code' command in PATH** from VS Code's Command Palette.
- **The submit shortcut** is Control+Option+S (Cmd+Option+S is Save All).
- **`/restricted/` projects:** not in iCloud Drive, and not in Desktop or Documents if iCloud syncs them (System Settings > Apple Account > iCloud > iCloud Drive > Desktop & Documents Folders). The kit warns about both ([Data on the SCC](#data-on-the-scc)).
- **File names:** a Mac's disk ignores case by default, so two results on the SCC named `Run1.log` and `run1.log` become one file when fetched. Names with accents may arrive in a different Unicode form than a job expects; plain ASCII names avoid both.
- **Sleep:** a closed lid ends the SSH session as on any laptop; the first command after waking asks for your password and Duo again ([After sleep or a restart](#after-sleep-or-a-restart)). `.DS_Store` and `._*` files are never uploaded.
- **OpenSSH's post-quantum notice:** macOS 26.3 and later may print a three-line notice when `scc session` connects, if the SCC's server doesn't offer a post-quantum key exchange. It's a notice, not an error. To silence it, add `IgnoreUnknown WarnWeakCrypto` and `WarnWeakCrypto no-pq-kex` to the `Host scc` block (your choice: it hides a security notice).

### Then, everywhere

2. **SSH.** Add this to `~/.ssh/config` (in WSL, on Windows), replacing `YOUR_BU_LOGIN`:
   ```
   Host scc
       HostName scc1.bu.edu
       User YOUR_BU_LOGIN
       PasswordAuthentication no
       ControlMaster auto
       ControlPath ~/.ssh/cm-%r@%h-%p
       ControlPersist 10h
       ServerAliveInterval 60
       ServerAliveCountMax 3
       ConnectTimeout 20
   ```
   - **What it does:** the first command of the day asks for your password and Duo. Everything after that reuses the open connection for up to 10 hours.
   - **The last three lines:** without them, a connection that was silently dropped (by sleep, the network or a VPN change) hangs the next command for about 15 minutes.
   - **Off campus:** connect to the BU VPN first.

3. **The scc command and the extension,** from a GitHub release (the newest is on the [Releases](https://github.com/Keenan-Wood/scc-kit/releases) page):
   ```bash
   uv tool install https://github.com/Keenan-Wood/scc-kit/releases/download/v1.3.4/scc_kit-1.3.4-py3-none-any.whl
   scc extension install          # the matching SCC Jobs extension, into VS Code
   scc doctor                     # checks the tools, the SSH block and the rest
   ```
   - `uv tool install` gives `scc` its own Python environment, and puts the command in `~/.local/bin`. It installs the release's wheel, the file the release workflow built and attested ([Developing the kit](#developing-the-kit)); no git is needed.
   - Reload any open VS Code windows (**Developer: Reload Window**).
   - VS Code also offers a **Get started with SCC Jobs** walkthrough that covers these steps.

## Set up a project

In the project folder (in a terminal: WSL's on Windows), or with **SCC: Set Up Project** in VS Code:
```bash
scc init
```

**What it asks:**
- **The first time on a computer:** your lab's SCC project (`yourproject`), which becomes your default for every project. The SSH host isn't asked: the kit uses the `Host scc` block from [Install, step 2](#install-once-per-computer) (or another block whose `HostName` is an SCC login node). A server name such as `scc1.bu.edu` given to `--host` or `scc config set --user host` is turned into its block's alias, since ssh applies the block's settings only when connecting by alias.
- **For this project:** the folder on the SCC (`remote_dir`, e.g. `/projectnb/yourproject/you/project`) and a default job name.

**What it writes:**

| File | What it's for |
|---|---|
| `scc.toml`, or `[tool.scc]` in `pyproject.toml` if there is one | this project's settings |
| `~/.config/scc/config.toml` | your defaults (first run only) |
| `.sccignore` | paths never uploaded (if missing) |
| `.claude/skills/scc-jobs/` + one line in `CLAUDE.md` | the kit's Claude Code skill: how to write, check and size jobs |
| `.claude/settings.json` | Claude Code may preview and generate jobs (it asks you first); commands that submit or contact the SCC are denied |
| `.claude/hooks/scc-guard.sh` | the hook that blocks those commands however they're written |
| `.gitignore` | `.scc/` (git projects only) |

Running `scc init` again is safe. It changes nothing that is already current, and after an upgrade it refreshes the kit's files. No kit code is copied into the project.

## Daily use

1. **Make a job.**
   - **New Job wizard:** **SCC: New Job…** in VS Code, or `scc new` in a terminal.
   - **A spec:** write `jobs/NAME.py` and run `scc new jobs/NAME.py`.
   - Claude Code can do either. See [Making jobs](#making-jobs).
2. **Look at it.** Open `jobs/NAME.sh` (generated) or the spec. `scc preview jobs/NAME.sh` runs the full check locally and shows what would be uploaded.
3. **Submit.** With the script or spec open, press **Ctrl+Alt+S** (Control+Option+S on a Mac; it works only on `jobs/*.sh` and `jobs/*.py`), or click the cloud button in the editor title. The confirmation picker shows where the project goes and starts on **Don't submit**: choose **Submit** to send it.
   - **Check:** runs in a terminal. If anything fails, the terminal stays open and nothing is submitted.
   - **Picker:** at the top of VS Code it shows the key points (project, h_rt, array size and cores, GPUs, expected time, upload size, expected results, the [storage quota](#storage-quota)) and any warnings, with **Submit** and **Don't submit**.
   - **Submit:** uploads the project with rsync and runs `qsub`. If the SSH session is closed, that terminal asks for your password and Duo.
   - **From a terminal:** `scc submit jobs/NAME.sh` asks y/N after the check instead, with the quota shown just above.
4. **Follow it.** The status bar shows progress (e.g. `sweep 12/40 · ~18m`). Click it for the job list and logs; hover for details. **SCC: Open Dashboard** gives a page with every task.
5. **Results** come back to `results/` and `logs/` by themselves when the job leaves the queue. **SCC: Fetch Results** (`scc fetch`) does it at any time.

**Task terminals** close by themselves on success. A failed one stays open until you press Enter. Submit, session, queue, fetch and cancel are logged with their output in `.scc/tasks.log` (moved to `tasks.log.1` at 1 MB); passwords and Duo never pass through it.

## Making jobs

The kit's rules for job scripts are built in. You say what each run (a **call**) does and roughly how long it takes; `scc new` chooses:
- the job type;
- how many calls each array task runs;
- the array size and `-tc`;
- `h_rt` and `EXPECT`;
- for pools, the budget and deadline.

It writes `jobs/NAME.sh`, plus `jobs/NAME.tasks` (one call per line) or `jobs/NAME.units` (worker pools).

### A spec: wrap a Python function
`jobs/phi_sweep.py`:
```python
from scc_kit import Job

job = Job("phi_sweep", minutes=12, cores=4,                   # minutes: typical time per call
          summary="phi sweep: 3 phi x 10 seeds",
          description="What it's for.\nWhat to look for in the results.")
job.map("src/model.py:run_case",                              # a function in the project
        phi=[0.1, 0.2, 0.3], seed=range(10),                  # every combination: 30 calls
        out="results/sweep/phi{phi}_s{seed}.npz")             # {fields} filled from the other arguments
```
```bash
scc new jobs/phi_sweep.py
#  wrote jobs/phi_sweep.sh and jobs/phi_sweep.tasks
#    type: array (30 calls of similar length)
#    array: 10 tasks x 3 call(s) (~36 min each), 8 at once, 2 wave(s)
#    30 calls; h_rt 1:10:00, EXPECT 1:12:00; 4 core(s)
```
- **Ways to add calls:**
  - `job.map(target, **params)`: every combination (a grid);
  - `job.zip(target, **params)`: lists side by side;
  - `job.calls(target, [{...}, {...}])`: an explicit list;
  - `job.command("python fit.py --seed {seed}", seed=range(20))`: shell commands;
  - `job.run("python train.py")`: one command.
  - A target is `path/to/file.py:function` or `package.module:function`, relative to the project root. `scc new` checks that the function exists and that the arguments match its parameters.
- **Settings**, each optional (the rest come from your [configuration](#configuration), table `job`):
  - `minutes`: the typical time per call;
  - `max_minutes`: the longest a call may take, when times vary a lot;
  - resources: `cores`, `gpus`, `gpu_c`, `gpu_memory`, `mem_per_core`;
  - `kind`: `auto`, `array`, `pool` or `single`;
  - `h_rt`: a fixed time limit;
  - `includes`: ignored inputs the calls read;
  - `modules`, `summary`, `description`.
- **How `kind="auto"` chooses:**
  - one call, or under an hour of work in all → a single job that runs the calls in turn;
  - GPU work, or very uneven times → a [worker pool](#worker-pools-and-checkpoints);
  - otherwise → an array.
- **On the SCC** each call runs as `python3 "$SCC_KIT/scc_run.py" --job NAME --call N TARGET 'JSON'`. That's a small runner the kit uploads at submit. It imports your function using the job's own Python (the [SCC env](#python-environments)), so arguments must be JSON values.
  - A function's **return value** is saved under `results/.runs/NAME/`, one file per call named by a hash of the call (target and arguments), with the arguments, the job and task IDs and the time, so a small function doesn't have to write files and an edited spec never mixes up old results.
  - An exception fails the call (exit 1).
  - `raise SystemExit(3)` after saving a checkpoint means "stopped, resubmit" ([Checkpoints](#checkpoints)).
- **Changing a job:** edit the spec and run `scc new jobs/NAME.py` again. Generated scripts say so at the top. `scc new` never overwrites a script it didn't make (`--force` to do it anyway).

### The wizard
`scc new` with no arguments, or **SCC: New Job…**, asks:
- what each call runs: a function (it then asks for each of the function's parameters), a command with `{placeholders}`, or one command;
- the parameter values (`0.1,0.2,0.3`, or a range: `0..9`, or `0:10` as in Python, also 0 to 9);
- roughly how many minutes a call takes;
- cores and GPUs, a name, and a summary.

It saves the answers as `jobs/NAME.py`, so the next change is an edit, and writes the job.

### Flags, for one-liners
```bash
scc new sweep --call src/model.py:run_case --grid phi=0.1,0.2,0.3 --grid seed=0:10 --minutes 12 --cores 4
scc new fits  --command "python scripts/fit.py --seed {seed}" --grid seed=0:20 --minutes 45
scc new train --run "python scripts/train.py" --minutes 240 --gpus 1
```
These write the same spec as the wizard (`jobs/NAME.py`) and then the job. `--dry-run` shows the plan without writing anything.

### Pilots: when you don't know how long a call takes
1. `scc new jobs/NAME.py --pilot` writes `NAME_pilot`, a short single job that runs the first 3 calls, with a conservative `h_rt` of 3:00:00. The wizard does this when you answer *unknown*.
2. Submit the pilot and let it finish.
3. `scc new jobs/NAME.py --from-pilot` reads the measured times from its log, saves `minutes` (and `max_minutes` if the times varied a lot) into the spec, and writes the real job.

### Templates and examples
- `scc new NAME --template array|single|pool` gives a template to fill in by hand, with your project and the job name already filled in. Follow [the rules](#job-types-and-rules) yourself.
- `scc new --example sum_test|gpu_test|fetch_test|pool_test|net_test` adds a small working job: a first test, a GPU access test, a fetch test, a worker-pool test that shows "stopped · resubmit", and a network test that checks a batch node can download Python packages (PyPI), Python itself (GitHub) and compile C.

## Configuration

Each setting's value comes from the first of these that sets it:
1. an `SCC_<KEY>` environment variable, e.g. `SCC_REMOTE_DIR`, `SCC_LIMITS_MAX_TC`;
2. **this project:** `scc.toml`, or `[tool.scc]` in `pyproject.toml`;
3. **your defaults:** `~/.config/scc/config.toml`;
4. the built-in default.

Any setting can go in either file. The "usual home" below is only where `scc init` puts it.

- `scc config` lists every setting with its value and where it came from, down to the file and line.
- `scc config set KEY VALUE` changes this project's file and keeps its comments; `--user` changes your defaults. Values are checked first.
- `scc config edit [--user]` opens the file. The files list every setting, with a comment saying what it does.
- `scc config path` prints where the files are.
- In VS Code: **SCC: Open Settings** (this project, or your defaults) and **SCC: Show Settings**.
- Every command checks the settings first and names the file and line of any problem.

| Setting | Default | Usual home | What it does |
|---|---|---|---|
| `host` | `"scc"` | your defaults | SSH Host alias for the SCC in ~/.ssh/config |
| `project` | `""` | your defaults | your lab's SCC project, used as `#$ -P` in every job |
| `require_buyin` | `false` | your defaults | job scripts must request `-l buyin` |
| `limits.max_hrt` | `"12:00:00"` | your defaults | longest h_rt allowed (H:MM:SS; at most 720:00:00) |
| `limits.max_tc` | `16` | your defaults | most array tasks running at once (-tc) |
| `limits.max_cores` | `32` | your defaults | -tc × cores per task must not exceed this |
| `limits.max_gpus` | `4` | your defaults | most GPUs at once: per job, and -tc × GPUs per task |
| `limits.shared_gpus` | `2` | your defaults | GPUs per user at once in the shared GPU queues (SCC quota) |
| `limits.max_cores_per_gpu` | `8` | your defaults | most cores per GPU |
| `scc_tz` | `"America/New_York"` | your defaults | the SCC's time zone: qstat and qacct print times in it, whatever your computer's zone |
| `polling.queue_sec` | `60` | your defaults | poll this often (s, at least 30) in a job's first 10 minutes of waiting to start; after that every 5 minutes, or this often if it's longer |
| `polling.long_min` | `15` | your defaults | routine poll interval in minutes (0 = only near expected ends) |
| `job.cores` | `1` | your defaults | cores per call for generated jobs, unless a job says otherwise |
| `job.modules` | `["python3"]` | your defaults | modules generated jobs load (names such as `python3/3.12.4`) |
| `job.gpu_c` | `"6.0"` | your defaults | lowest GPU compute capability for generated GPU jobs |
| `job.mem_per_core` | `""` | your defaults | memory per core for generated jobs, e.g. `"4G"` (empty: SCC default) |
| `job.target_minutes` | `30` | your defaults | how long each array task of a generated job should run (10–60) |
| `tools.rsync` | `""` | your defaults only | the rsync to run, version 3 or later, as a full path (empty: the first rsync 3 on PATH or in Homebrew's folders) |
| `guard.strict` | `false` | your defaults only | Claude Code's guard asks you whenever it can't tell whether a command reaches the SCC (false: only when the command names one) |
| `remote_dir` | `""` | project | where this project is mirrored on the SCC: a plain path (letters, digits, `. _ + - /`) under a project space (/project, /projectnb, /projectnb2, /projectnb3), a restricted one (/restricted, /rproject, /rprojectnb, /rprojectnb2) or a home directory (/usr, /usr1 to /usr4, /ad) |
| `job_name` | `""` | project | default job name (-N) for this project |
| `fetch_dirs` | `["results", "logs"]` | project | top-level folders copied back from the SCC (and never uploaded); no spaces, `.` or `..` |
| `python_env` | `"auto"` | project | auto: build the SCC Python env from uv.lock at submit; none: never |
| `env_prune_days` | `14` | project | remove SCC Python envs no job has used for this many days |
| `upload_warn_mb` | `500` | project | warn when the upload set is larger than this |
| `resume_exit` | `3` | project | exit status meaning "saved its work, resubmit to continue" (0 = off) |

`host`, `project`, `require_buyin` and `limits.*` are yours: if a project's own settings file sets them (for example a repository you cloned), every command that reaches the SCC says so, and `scc doctor` lists them. `tools.rsync` names a program the kit runs, and `guard.strict` sets how Claude Code's guard checks commands ([Claude Code](#claude-code)), so a project's settings file can't set either: every command refuses them there.

Raise `limits.max_hrt` only after checking your buy-in group's time limits. The SCC's own limits apply whatever it says: h_rt up to 720 hours on shared nodes and 48 hours for GPU jobs, and most buy-in nodes run other groups' jobs only up to 12 hours.

VS Code's own settings for the extension (**Settings → SCC Jobs**):
- `scc.notifications`: `all`, `failures` or `off`;
- `scc.autoStartWatcher`;
- `scc.cliPath`: if `scc` isn't on the login shell's PATH (WSL's, on Windows);
- `scc.installSource`.

## Commands

| Command | Does | VS Code |
|---|---|---|
| `scc init` | set up or upgrade this project | SCC: Set Up Project |
| `scc config [set\|edit\|path]` | settings | SCC: Open / Show Settings |
| `scc doctor` | check this computer's and this project's setup | SCC: Check Setup |
| `scc extension install` | install or update the VS Code extension | |
| `scc new …` | make a job (wizard, spec, flags, template, example) | SCC: New Job… |
| `scc preview JOB` | check a job script and show the upload set (local) | |
| `scc submit JOB` | check, confirm, upload, qsub (`JOB` may be a spec) | SCC: Submit Job Script (Ctrl+Alt+S) |
| `scc session` | log in (password + Duo); also catches up after sleep | SCC: Open Session |
| `scc queue` | check the queue now; record and fetch finished jobs | SCC: Refresh Queue |
| `scc cluster` | refresh your SCC limits and GPU totals (also at most daily when a session opens) | |
| `scc fetch` | copy `results/` and `logs/` back | SCC: Fetch Results |
| `scc cancel ID` | qdel a job of this project | SCC: Cancel Job… |
| `scc status` | the local job record (no SCC contact) | SCC: Job Status |
| `scc dashboard [--open]` | write (and open) `.scc/dashboard.html` | SCC: Open Dashboard |
| `scc watch [--start]` | the polling loop (`--start`: in the background) | SCC: Watch Jobs |
| `scc pool status\|check --units FILE` | worker-pool progress and checks (local) | |

The extension's commands also appear under **Tasks: Run Task → scc**, so no `.vscode/tasks.json` is needed.

## Job types and rules

These are what `scc new` applies and what the check enforces. Follow them when you write a script by hand.

- **Array job:** many independent calls of similar length, packed so each task runs 10 to 60 minutes. The task count is ceil(calls / calls per task). `-tc` ≤ `limits.max_tc`, with `-tc` × cores ≤ `limits.max_cores`.
- **Worker pool:** independent units of uneven or unknown length, GPU work, or work shared by CPU and GPU workers. See [below](#worker-pools-and-checkpoints).
- **Single job:** one run that can't be split. Runs longer than 12 hours should [checkpoint](#checkpoints).
- **Every job:**
  - `-P <project>`, `-cwd`, an explicit `-l h_rt` within `limits.max_hrt`, and `-l buyin` if `require_buyin` is set;
  - `-pe omp N` with N from 1 to 28, 32 or 36 (RCS recommends 1–4, 8, 16, 28 or 36), and code that uses no more than N cores (`OMP_NUM_THREADS=$NSLOTS`): the SCC stops jobs that use more processors than they requested;
  - h_rt ≈ 1.5 × the expected time + 15 min;
  - the `# SUMMARY:`, `# EST:`, `# EXPECT: H:MM:SS` and `# DESCRIPTION:` lines (the dashboard shows the description);
  - `# SCC-RESULTS: SIZE`, the total the job leaves on the SCC (`results=` in a spec; [Storage quota](#storage-quota));
  - a final newline and LF line endings.

**What the check enforces:**
- the project, buy-in and h_rt rules above (a missing `-cwd` is only a warning);
- the SCC's limits, whatever the settings say: h_rt up to 720:00:00 (48:00:00 for GPU jobs), `-pe omp` values, and a warning when h_rt is over 12:00:00 without `-l buyin` (most buy-in nodes won't run it);
- array limits;
- GPU rules:
  - whole GPUs within `limits.max_gpus`;
  - a warning above `limits.shared_gpus` at once;
  - at most `limits.max_cores_per_gpu` cores per GPU;
  - well-formed `gpu_c`, `gpu_type` and `gpu_memory`;
  - no `CUDA_VISIBLE_DEVICES` assignments;
  - a warning without `gpu_c`;
- the script's own `-v` settings: `NAME` or `NAME=value` with plain characters (letters, digits, `_ / . + : -`). Refused: names starting with `SCC_` (the kit's), `CUDA_VISIBLE_DEVICES`, names the scheduler sets (`NSLOTS`, `JOB_ID`, `JOB_NAME`, `SGE_TASK_ID`, `TMPDIR`), and names that look like credentials (`KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD` or `CREDENTIAL` in them): qsub's command line and `qstat -j` show `-v` values, so give a job a key in a file only you can read. Submitting passes the settings with the kit's own, since `qsub -v` on the command line may replace a script's;
- the pool checks ([below](#what-the-check-step-adds-for-pools));
- `.sccignore` without `!` lines or CRLF;
- `# SCC-INCLUDE:` paths that exist, aren't inside `results/` or `logs/`, and aren't credentials or keys;
- a `# SCC-RESULTS:` size it can read (`500M`, `2G`, `1.5T`);
- a `remote_dir` in a restricted space (`/restricted/`, `/rproject…`) only with a host that connects to `scc4.bu.edu` (see [Data on the SCC](#data-on-the-scc)).

It can't check that array tasks run at least 10 minutes. That depends on your time estimate, which the `# EST:` line shows on the confirmation screen.

## GPU jobs

Request GPUs only when the code uses them, in whole GPUs: `-l gpus=N` (`gpus=` in a spec). BU's rules, from its [GPU computing](https://www.bu.edu/tech/support/research/software-and-programming/gpu-computing/) and [batch job](https://www.bu.edu/tech/support/research/system-usage/running-jobs/submitting-jobs/) pages:
- `-l gpus=N` is required for a GPU node.
- Prefer `-l gpu_c=X.Y` (a minimum compute capability) over `gpu_type`, so jobs can also run on newer GPUs. `gpu_type` takes no memory suffix (`A100`, not `A100-80G`). `-l gpu_memory=#G` sets the minimum memory per GPU.
- The scheduler sets `CUDA_VISIBLE_DEVICES`; never change it. Code sees its GPUs as devices 0..N-1.
- GPUs run in exclusive mode for jobs. `#$ -v COMPUTE_MODE=Default` runs them in default mode; submitting passes a script's `-v` settings on with the kit's own.
- Shared GPU jobs run at most 48 h. The check refuses longer GPU jobs even if `limits.max_hrt` is raised, and `scc new` caps them there.
- On the SCC, `qgpus -v` lists GPU types, compute capabilities and availability.

**2 GPUs per user at once.** The SCC's quota `shared_gpu_queue_limits` allows each user at most 2 GPUs at once in the shared GPU queues, whatever `-tc` says. More tasks start only when idle buy-in GPUs (the `*-pub` queues) are free.
- **For example:** a 4-task array with 1 GPU per task usually runs 2 tasks, then the other 2. Plan `EXPECT` and budgets for that.
- **Pools:** prefer [worker pools](#worker-pools-and-checkpoints) for GPU work, which `scc new` does. When CPUs can also do the work, a CPU pool on the same units file keeps it moving while the GPUs wait.
- **More than 2 GPUs:** a job needing that runs only on idle buy-in nodes.
- **Cores:** a separate rule caps each user at 16 cores in the a40/a100/h200/l40s/rp6k queues. 8 cores per GPU keeps 2 GPUs within it.
- **Checking:** `qquota -u $USER` shows your usage while jobs run.

**Your limits and the GPUs, from the SCC (`scc cluster`).** The kit keeps a snapshot of the SCC facts its checks need, refreshed by `scc cluster` and, at most once a day, when a session opens:
- **Your limits:** the quota rules (`qconf -srqs`) that apply to every user, to you or to your project, e.g. 2 GPUs and 16 cores at once in the shared GPU queues. `scc doctor` compares them with `limits.shared_gpus` and `limits.max_cores_per_gpu` and gives the `scc config set` command if they differ.
- **GPUs:** `qgpus -v` totals per model, compute capability and memory, split into shared, buy-in (usable only when idle) and not usable. The job check then says which GPUs match a request and how many are free, e.g. ` GPUs on the SCC matching gpu_c >= 8.0: 10 shared (A100 80G, A40 48G, H200 144G; 1 free), 12 on buy-in nodes when idle (7 free)`, and warns when no GPU matches or only buy-in GPUs do.
- **What leaves the SCC:** the reduction happens on the login node, so other users' names and projects, hostnames and buy-in group queues never reach your computer. The snapshot lives in your user cache (`~/.cache/scc-kit/cluster.json`), not in a project, and `.scc/status.txt` gets one `SCC:` line (your limits and free shared GPUs). Nothing about other users' jobs is read.

**CUDA:** uv CUDA wheels (torch) bring their own runtime; `module load cuda` only for nvcc or toolkit libraries. **`scc new --example gpu_test`** checks GPU access:
- `CUDA_VISIBLE_DEVICES`, `nvidia-smi`, a small CUDA program, and a sum of 1..100 on the GPU;
- each step is written to `results/gpu_test.txt` as PASS or FAIL;
- if the project has no GPU access, `qsub` refuses the job at submit time.

## Worker pools and checkpoints

An array divides the work evenly in advance. A **worker pool** shares it out as it runs: each array task is a worker that claims the next unfinished unit, runs it, and repeats while the next one fits in its time budget. The worker is `$SCC_KIT/scc_pool.py`, which the kit uploads at submit. Units are listed in `jobs/NAME.units`. `scc new` writes pools for GPU work and uneven times, and `scc new NAME --template pool` gives one to fill in.

### How a pool works
- **Units file:** one unit per line, `<where> <kind> <command>`, in priority order.
  - `where` is `cpu`, `gpu` or `any`;
  - `kind` labels the time estimate;
  - commands run from the project root and write under `results/`.
  - The first 120 characters of each command name its claim, so they must differ between units.
- **Claims:**
  - A worker claims a unit by creating a folder under `results/.pool/<units name>/`. `mkdir` is atomic on the SCC's shared filesystem, so exactly one worker gets each unit.
  - **On success** the worker writes `done.json` there.
  - **On failure** it releases the claim, and another worker retries the unit, up to `--attempts` times (2 by default).
  - **A killed task** leaves its claim behind. Once that claim is older than `limits.max_hrt` + 30 min, the next worker to try the unit releases it.
- **Resubmitting runs only what's missing.** Claims stay in `results/` on the SCC between submits. Fetching copies them back, so `scc pool status --units jobs/NAME.units` shows what is done, claimed, failed out and left. The check step shows the same counts.
- **Budget:** a worker starts a unit only if its elapsed time plus the unit's estimate fits in `BUDGET`.
  - The estimate is `EST` (`kind=MIN`) until the worker has timed a unit of that kind; then it is 1.2 × the longest that worker ran.
  - `--est-floor` keeps `EST` as a lower bound, for heavy-tailed times.
- **Sizing:**
  - `-tc` = `-t`;
  - h_rt ≈ `BUDGET` + the longest unit + 15 min;
  - `DEADLINE` at least 10 minutes before h_rt;
  - `EXPECT` ≈ the total unit time ÷ the workers at once, plus the longest unit.
- **Logs:** `=== start <command>`, the output, `=== exit N after S s | <command>`, and `=== worker done: …` with the reason it stopped.

### CPU and GPU on one queue
Copy the pool script twice with the same `UNITS`: one with `DEVICE=cpu`, one with `DEVICE=gpu` and the GPU directives. Submit both.
- **The units file:** `gpu` lines at the top (e.g. blocks of 8 cases fitted in one batch on the GPU), and `cpu` lines (single cases) listed from the last case down.
- **How they meet:** the GPUs work up from the front and the CPUs down from the back, meeting wherever their speeds put them. You don't have to guess the split, and a long wait for GPUs just leaves more of the work to the CPUs.
- **Shared cases:** when a GPU block and a CPU single name the same case, the command claims each case and skips those taken:
```bash
python3 "$SCC_KIT/scc_pool.py" claim results/sweep/claims case_17 || echo "case 17 taken"   # exit 0: yours
python3 "$SCC_KIT/scc_pool.py" release results/sweep/claims case_17                         # if it didn't finish
```
- **Example:** a simulation-based calibration with 100 replications, run this way:
  - `jobs/sbc_gpu.sh`: 4 GPU workers on blocks of 8, from replication 0 up;
  - `jobs/sbc_cpu.sh`: 8 CPU workers of 4 cores on single replications, from 99 down;
  - both on `jobs/sbc.units`, each replication claimed on its own.

### Checkpoints
Work that could run past h_rt, or that needs more than 12 hours in total, should save its progress and stop in time, so that a resubmit continues it.
- **The deadline:** pools pass `SCC_DEADLINE` (epoch seconds) to every unit, with `SCC_DEVICE`, `SCC_POOL_SLOT` and `SCC_POOL_UNIT`. Single and array jobs (generated, and the templates) set it too: the job's h_rt from its start, less up to 10 minutes.
- **Exit 3 means "stopped, resubmit"** (`resume_exit`).
  - The worker releases the unit without counting a failure, takes no more units, and exits 3 itself.
  - Other workers of the same job leave the unit alone, since they're just as near their deadlines.
  - The kit shows the task as **stopped** (amber `name 2 stopped · resubmit`), not failed.
- **The pattern:** save atomically, resume if there is a saved state, and stop before a step that might not finish in time.
  ```python
  import os, pickle, time
  ckpt = "results/run1/state.pkl"
  state = pickle.load(open(ckpt, "rb")) if os.path.exists(ckpt) else init_state()
  deadline = float(os.environ.get("SCC_DEADLINE", "inf"))
  step_s = None
  while not state.done:
      if step_s and time.time() + 1.1 * step_s > deadline:
          raise SystemExit(3)                       # saved: resubmit to continue
      t0 = time.time()
      state = advance(state)                        # one step: a segment of draws, epochs, ...
      step_s = time.time() - t0
      with open(ckpt + ".tmp", "wb") as f:
          pickle.dump(state, f)
      os.replace(ckpt + ".tmp", ckpt)               # atomic: a kill never leaves half a file
  write_results(state)
  ```
- **Split, checkpoint, merge:** for one long computation made of independent parts, e.g. MCMC chains:
  - run one part per array task, each checkpointing;
  - the task that finds all parts done does the merge, under a `mkdir` lock, and writes a done marker;
  - for example, `scripts/chain_tasks.py` run by an array job `jobs/chains_cpu.sh`, one chain per task.

### Cores and GPUs in pools
- **Core pinning:** some frameworks (JAX/XLA, some PyTorch operations) ignore `OMP_NUM_THREADS`. Generated jobs and the templates therefore pin each task to its `NSLOTS` cores with `taskset`, at different offsets for tasks that share a node.
- **GPU preflight:** a worker on a node without a usable GPU would fail every unit it claims. The scripts check `nvidia-smi -L` first and exit before claiming anything. For JAX, also set `JAX_PLATFORMS=cuda` or `cpu`.

### What the check step adds for pools
- **Refuses:** a missing or malformed units file (bad `where`, duplicate claim names, CRLF), or a `DEADLINE` less than 10 minutes before h_rt.
- **Warns about:**
  - budgets that could reach h_rt or that end after the deadline;
  - kinds without an estimate;
  - more workers than units;
  - `-tc` < `-t` in CPU pools.
- **Shows** the pool's units, budget, deadline and last-fetched progress.

## Data on the SCC

Submitting copies the project to the SCC, so its data must be allowed there. BU's rules, from [Project disk space](https://www.bu.edu/tech/about/research/computation-blank/file-storage/proj-diskspace/) and the [Data Classification Policy](https://www.bu.edu/policies/data-classification-policy):
- **Public and Internal data** may go under `/projectnb` and `/project`, from any login node. This is the kit's usual setup.
- **Confidential data** (e.g. HIPAA limited data sets, dbGaP) only under `/restricted/projectnb` or `/restricted/project`, reached only through `scc4.bu.edu`. To use it, point a `Host` block at `scc4.bu.edu`, set `host` to it and `remote_dir` to the `/restricted/` folder; the kit refuses a `/restricted/` folder with any other host. `pquota` lists these spaces as `/rproject/NAME` and `/rprojectnb/NAME`; BU says to use them by their `/restricted/` path, but a `remote_dir` under `/rproject`, `/rprojectnb` or `/rprojectnb2` is accepted, and treated exactly as `/restricted/` (scc4 only, and Claude Code kept from the fetched results).
- **Restricted Use data** (e.g. HIPAA, individually identifiable health information) may not be stored on any part of the SCC. Keep it out of the project, or list it in `.sccignore`.

If you aren't sure how your data is classified, ask before uploading it (see [Help](#help-from-bu-research-computing)).

**Outputs carry their input's classification.** Results and logs fetched from a `/restricted/` project are Confidential data on your computer. BU's [Minimum Security Standards](https://www.bu.edu/policies/minimum-security-standards/) say such data shouldn't be stored in personal cloud services (Dropbox, OneDrive, Google Drive, iCloud) unless the service is approved, and to keep as few copies as possible. `scc doctor`, `scc preview` and `scc submit` warn when a `/restricted/` project sits in such a folder; to keep results on the SCC only, set `fetch_dirs` to `["logs"]`.

The kit also never uploads credentials or keys, even through `# SCC-INCLUDE:`. It matches their names in any case (`.ENV` as well as `.env`) and in any folder (`app/.streamlit/secrets.toml` as well as `.streamlit/secrets.toml`):
- **files:** `.env`, `.env.*`, `*.env`, `.envrc`, `.netrc`, `_netrc`, `.git-credentials`, `.pypirc`, `.npmrc`, `.yarnrc.yml`, `pip.conf`, `.condarc`, `.pgpass`, `.my.cnf`, `.s3cfg`, `.boto`, `.databrickscfg`, `.htpasswd`, `rclone.conf`, `.vault-token`, `.terraformrc`, `kaggle.json`, `credentials.json`, `client_secret*.json`, `token.json`, `token.pickle`, `service-account*.json`, `.streamlit/secrets.toml`, `*.tfstate*`, `*.tfvars`;
- **histories:** `.Renviron`, `.Rhistory`, `.bash_history`, `.python_history`, `.psql_history`;
- **folders:** `.ssh/`, `.aws/`, `.azure/`, `.gnupg/`, `.docker/`, `.kube/`, `.kaggle/`, `.huggingface/`, `.cache/huggingface/`, `.secrets/`, `.terraform/`, `.pip/`, `.config/gcloud/`, `.config/gh/`;
- **keys and key stores:** `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.ppk`, `*.kdbx`, `*.jks`, `*.keystore`, `*.ovpn`, `*.gpg`, and SSH keys (`id_rsa*`, `id_ed25519*`, …).

If a data file of yours has one of these names, rename it, or the job won't see it on the SCC.

## Storage quota

Space on the SCC is a quota: the lab's, per project space (`pquota` shows it; BU's free baseline is up to 1 TB per project), or yours in a home directory (10 GB, `quota -s`). A job that runs out of it fails partway, so submitting checks it before you confirm:
- **The job's estimate.** `# SCC-RESULTS: 2G` in the script (`results="2G"` in a spec, `scc new … --results 2G`) gives the total the job leaves on the SCC: results and logs. The check shows it; without one it says "no size estimate". Claude Code is told to give one, and to design jobs that keep only the results you need, in compact files.
- **The quota.** Submitting asks the login node (one ssh, through your session) for the quota of the space holding `remote_dir`, and shows the free space beside the upload (at most the upload set's size: rsync sends only changes) and the estimate. If they may not fit, a warning says so.
  - **In VS Code:** with an SCC session open (**SCC: Open Session**), the check step shows the quota in the picker. Without one, the picker says it's checked once you confirm; then, if the job may not fit, the submit terminal asks you again before anything is uploaded.
  - **In a terminal:** `scc submit` shows it just before its y/N.
  - It's advice, never a block: if `pquota` can't be read, or `remote_dir` isn't in a project space or your home directory, it says "not checked". BU's numbers are up to 5 minutes old.
- **Freeing space:** delete old results on the SCC (fetched copies on your computer stay: fetching never deletes), and SCC Python envs no job uses any more (`remote_dir/.envs/`; `env_prune_days` removes them after a while).

## Uploads and .sccignore

Each submit mirrors the project to `remote_dir`, except for:
- what `.sccignore` lists;
- the built-in exclusions: `.git/`, every Python environment, `__pycache__/`, `node_modules/`, `.claude/`, `.vscode/`, `.scc/`, macOS's `.DS_Store` and `._*` files, and credentials and keys ([above](#data-on-the-scc));
- the fetch folders at the top of the project (`results/`, `logs/`; a `src/pkg/results/` folder of code is uploaded).

Uploaded files can't be written by your group or others on the SCC (`--chmod=go-w`), whatever a Windows drive reports. rsync sends only what changed, but **uploads never delete anything on the SCC**. Keep large or unneeded paths out from the start.

- **`.sccignore`** uses rsync patterns:
  - `name` matches anywhere;
  - `/name` only at the root;
  - `dir/` folders only;
  - `*` stays within one folder level, `**` crosses folders;
  - no `!` re-includes (a bare `!` clears the whole list); `+ path` re-includes a path an earlier line excluded, as in rsync's own filter rules (`+ data/keep.csv` before `data/`);
- **`# SCC-INCLUDE: data/run3/ data/calib.csv`** in a job script uploads ignored inputs that this job needs (`includes=[...]` in a spec).
- **The preview** (`scc preview`, and the check step) shows the file count, the size, the five largest files and each include. It warns above `upload_warn_mb`.
- **Large shared inputs:** put data many jobs read on the SCC once, under `/projectnb/...`, and read it by absolute path.
- **The kit's own job files** (`scc_pool.py`, `scc_run.py`, `scc-env`) go to `remote_dir/.scc-kit/<version>/`, apart from the project. Jobs find them through `$SCC_KIT`.

## Python environments

- **Local environments are never uploaded.** Any folder with a venv or conda env is skipped, and listed on the confirmation screen.
- **With `uv.lock`, the SCC environment is made once per lockfile, at submit**, under `remote_dir/.envs/<hash of uv.lock and .python-version>`.
  - The same lockfile reuses the environment in under a second.
  - A changed lockfile makes a new environment next to the old one, so running jobs keep theirs.
- **Where it is built.** BU's login nodes are for light work: a process is stopped after 15 minutes of CPU time. So:
  - **Prebuilt packages only** (wheels for Linux, the usual case): installed on the login node at submit with `uv sync --no-build`, which only downloads and copies files.
  - **Anything that needs compiling** (a package published only as source, a git or local-path dependency, or a project built with maturin, scikit-build or meson-python): built by a short **build job** (4 cores, 2 hours, your project; with `-l buyin` if `require_buyin` is set, otherwise any node that takes it), and your job is submitted to wait for it (`-hold_jid`). The build job loads your job's `module load` modules, so code compiles against the libraries it runs with, and uses no more than its 4 cores.
  - **You still submit once.** `scc preview` and the confirmation screen say which way it will go, from `uv.lock`. On the login node, `--no-build` has the last word: whatever it refuses goes to the build job.
  - **Following it:** the build job appears in the status bar and `scc status` as `scc_env_<hash>`, and its log comes back as `logs/scc_env.<id>.log`. A second submit with the same lockfile waits for the same build job.
  - **If the build fails**, the build job stays in the queue in error state, so the job waiting for it never starts. Fix the cause (often a missing module: add its `module load` to the job) and submit again: that removes the failed build job, builds afresh, and moves the jobs that were waiting for it to the new build (keeping their other holds). Jobs also check that their environment is complete before running anything.
  - **If `uv.lock` changes while a build job still waits** in the queue, that build fails (it can't build a lockfile that is gone), and the job held on it can't start. The next submit says which jobs wait for such a build: cancel them and submit them again.
  - A failure on the login node (e.g. a network error) stops the submit before `qsub`.
- **Using it:** jobs get the path as `SCC_ENV`. Generated jobs and templates put it first on `PATH`, so calls just use `python`/`python3`.
- **Pruning:** an environment is removed when no submit or job has used it for `env_prune_days` days (`0`: never), and never sooner than `limits.max_hrt` plus a week, so a queued or running job keeps its own. uv's download cache, `.envs/.uv-cache`, which the environments are hardlinked from, is pruned after an environment goes, so the space comes back.
- **Your SCC login shell** doesn't matter: the kit's remote commands are plain commands, or a bash script sent to `bash -s`, so they work under tcsh or zsh too. `scc doctor` shows it (from the cluster snapshot).
- **Opting out:** `python_env = "none"`. Without uv, build an env from a requirements file as `scc new --example fetch_test` does.
- **Windows and WSL on the same folder** would share `.venv`. Give WSL its own with `export UV_PROJECT_ENVIRONMENT=.venv-linux` in WSL's `~/.bashrc`.

## Following jobs

- **The job record:** submitting records the job in `.scc/jobs.json` and starts a background watcher (`scc watch`; log `.scc/watch.log`) if none is running.
- **Expected time:** from the `# EXPECT:` line, or derived from h_rt.
- **Polling rates:** the watcher checks the queue (`scc queue`) at whichever rate comes first:
  - every minute while a job waits to start (`polling.queue_sec`), for its first 10 minutes; after that every 5 minutes (or `polling.queue_sec`, if it's longer), so jobs that wait hours for a GPU don't keep querying the scheduler;
  - not at that rate for a GPU job that is unlikely to start before one of your running jobs ends: its GPUs and those your running jobs hold exceed your share of the shared GPU queues (`limits.shared_gpus`), so only idle buy-in GPUs could take it sooner. Once the watcher has seen it in the queue, the rates below apply, which include every 5 minutes from shortly before the running job's expected end. With the long poll off (`polling.long_min = 0`) it is still checked every 15 minutes. Buy-in jobs (`-l buyin`), jobs asking for more GPUs than the share, and tasks on a group's own buy-in queues aren't counted;
  - every 5 minutes from 4 minutes before an expected end;
  - every 15 minutes otherwise (`polling.long_min`).

  It never tries to log in by itself.
- **When a job leaves the queue:** it records `qacct` results per task and fetches the results. A task that exited 3 is recorded as *stopped*.
- **What a job used, and advice.** From those same `qacct` records (no extra SCC queries, and only your own jobs), the kit keeps per task the wall time, CPU time and slots, peak memory (virtual and resident), the queue and the time waited to start, and for failed tasks a plain reason (e.g. "reached h_rt", "killed (SIGKILL)", "couldn't open its log file"). For the job it shows one line, such as `longest 0:31:05 of h_rt 12:00:00 · ~1.2 of 8 core(s) busy · peak mem 2.1 GB · waited 0:04:10 to start`, and suggestions where they apply:
  - **h_rt:** tasks stopped at h_rt, or an h_rt far longer than needed (suggests 1.5 × the longest task + 15 min; shorter jobs often start sooner);
  - **cores:** tasks that kept far fewer cores busy than requested (CPU jobs of 5 minutes or more), or more than requested, which the SCC stops;
  - **memory:** a peak within 10% of `mem_per_core` × cores, or tasks killed early;
  - **failures** with a known cause.

  **GPU jobs' peak memory** is their largest process's resident memory, shown as `peak mem 2.1 GB (largest process)`. A GPU job's virtual size counts the address space CUDA reserves, and memory-mapped files such as model weights in full, so it reads far above what the job uses. A job of several processes (a model server, say) uses more than its largest process: measure it in the job itself before sizing `mem_per_core`.

  They appear in `scc status`, `.scc/status.txt`, on the dashboard (with a *Cores busy* column per task) and in the notification when the job finishes.
- **Reading the record:** `scc status` (and `.scc/status.txt`, the same text, rewritten on every change) reads it without contacting the SCC.
- **Dashboard:** `.scc/dashboard.html` shows every job with a progress bar, its description, one square per task, and a task table with links to the logs.

**The status bar** (SCC Jobs):

| Shows | Meaning |
|---|---|
| `sweep 12/40 · ~18m` | running: tasks done, time left |
| `sweep queued` | waiting in the queue |
| `sweep done · fetching` | finished, results being fetched |
| `sweep 40 ok` | finished and fetched (clears once you've opened the job list) |
| `sweep 2 failed` (red) | failed tasks or an error state |
| `sweep 2 stopped · resubmit` (amber) | tasks saved their work and stopped before h_rt; resubmit |
| `sweep 12/40 · log in` (amber) | jobs active but the SSH session is closed |
| plug icon | jobs active but the watcher isn't running |

- **Click** for the job list: each job's log, cancel buttons, and actions (new job, open session, refresh, dashboard, status, settings).
- **Notifications** appear when results arrive, when tasks fail or stop, and when the session closes while jobs are active (`scc.notifications`).

## After sleep or a restart

- **Short sleep:** the watcher keeps running in WSL, but the SSH session usually dies. The watcher records the session as closed: the status bar turns amber (`log in`) and the dashboard says so. Click **Open session** once. It logs in, catches up on whatever finished, and makes sure the watcher runs.
- **Restart, or WSL shut down:** when the extension sees active jobs and no watcher, it restarts the watcher (at most once every 10 minutes; `scc.autoStartWatcher`). Without the extension, run `scc watch --start` or `scc session`.
- **Logging out (Linux):** a desktop logout may stop the watcher with the rest of your session. Jobs keep running on the SCC; at the next login the extension restarts the watcher, or `scc session` catches up.

## Cancelling a job

The ⊘ button in the job list, the **Cancel** link in the hover, **SCC: Cancel Job…**, or `scc cancel ID`.
- **Confirming:** each shows the job and how many running and queued tasks it stops before running `qdel`. Only jobs this project tracks can be cancelled.
- **Afterwards:** the job is recorded as **cancelled**, not failed, and its logs and results so far are fetched.

## Claude Code

`scc init` sets Claude Code up for the kit.
- **The skill:** `.claude/skills/scc-jobs/` teaches Claude the kit: when to use the SCC, the workflow (spec, `scc new`, `scc preview`, hand-over), job types, and reference files for rules, GPUs, pools and checkpoints, data and uploads, and sizing from finished jobs.
  - Claude loads it when the task calls for it (or when it works on files in `jobs/`); you can also start it yourself: `/scc-jobs sweep run_case over phi and 10 seeds`.
  - It reads your current limits with `scc config`, so it never goes stale; `scc init` replaces it on upgrades.
  - `CLAUDE.md` gets one sentence pointing to it, which also says never to run commands that contact the SCC.
- **The permissions:** `.claude/settings.json`:
  - lets Claude run `scc status`, `scc pool status|check`, `scc config`, `scc doctor` and `scc dashboard` without asking;
  - asks you before `scc new` and `scc preview` (on a spec, `jobs/NAME.py`, both run its Python), and before Claude edits `scc.toml`, `.sccignore`, `.scc/` (the job record) or `.claude/` (these rules and the hook). Edits to `[tool.scc]` in `pyproject.toml` aren't gated: asking before every dependency change would be too much;
  - denies anything that contacts the SCC or changes the job record or settings, as well as `ssh`, `rsync`, `qsub` and `qdel`.
- **The guard hook:** `.claude/hooks/scc-guard.sh` checks every shell command Claude runs and blocks those that reach the SCC however Claude is likely to write them, by accident or on a second, slightly different try: another path to `scc`, `uv run` or `uvx`, `python -m scc_kit`, `wsl.exe -e`, `bash -c '…'`, `sudo`, `env`, `timeout`, `xargs`, `parallel`, `find -exec`, `eval`, a shell reading a pipe or a here-document, line continuations, comments, and other spellings: `SSH` or `C:\…\ssh.exe` (Git Bash and macOS find them as ssh). Claude Code's PowerShell tool (Windows) is checked too, and so is the command text of `cmd /c` and `powershell -Command`: such a program where a statement starts is blocked; `iex`, `Start-Process` or `Invoke-Command` with one named in their text asks you. Windows-opened folders need Git Bash, which the hook runs in. It is registered with `"onFailure": "block"`, so a hook that fails to run blocks the command; that needs Claude Code 2.1.295 or later.
- **The installed kit is yours too:** the guard blocks Claude writing to the installed `scc` (its uv tool folder and `~/.local/bin/scc`), the SCC Jobs extension, or a project's `.claude/hooks/`, `.claude/skills/scc-jobs/` and `.claude/settings*.json` (which run the guard; Claude's Edit tool asks you before changing those), and installing, upgrading or removing them (`uv tool`, `pip`, `code --install-extension`); `uv tool install` from a folder or wheel asks you, since it may be the kit. `scc init` adds deny rules for Claude Code's file tools on the same places. Reading them is fine. Updating the kit is yours: `uv tool install --force …`, then `scc init`. Should a file change anyway, `scc doctor` names it (it checks every installed file against the release's hashes), and `scc submit`, `session`, `fetch` and the rest stop before contacting the SCC when the engine or a file it uploads was changed.
- **When the guard asks you:**
  - **Relaxed, the default:** it asks when a command names one that reaches the SCC but the guard can't be sure it runs. Examples: `$(which scc) submit`, `echo 'scc submit x' | bash`, a `tmux` command string, `iex` in PowerShell. (A command string the guard can read, as `bash -c '…'` or `su -c '…'`, is checked command by command, and `ssh` there is blocked.) What it merely can't read (a command name in a variable, `scc $(cat x)`, an unclosed quote) goes to Claude Code's own permission rules, which may still ask.
  - **Strict:** it asks whenever it can't tell. Use it if you run Claude Code with broad permissions (an allow rule for every command, or permission prompts bypassed), or for a sensitive project.
  - **Switching:** `scc config set --user guard.strict true` (or `false`) in your own terminal. The setting is yours: a project's settings can't set it, and Claude is denied `scc config set` and editing `~/.config/scc/`. In strict mode, a command that names these settings asks you.
  - **Where the guard reads it:** the hook reads no settings file. `scc config set --user guard.strict` and `scc init` keep a copy, `~/.config/scc/guard-strict` (present when strict); in WSL also in your Windows profile (`%USERPROFILE%\.config\scc\guard-strict`), for folders opened in Windows, whose hook runs in Git Bash. No other command changes it. If you edit the settings file by hand, `scc config edit --user` or `scc init` brings the copies in step, and `scc doctor` says when they aren't.
  - In the PowerShell tool, an encoded command asks in both modes: the guard can't read it at all.
  - **Blocks are the same in both modes.**
- **Start Claude Code in the project folder:** Claude Code reads `.claude/settings.json` (the rules and the hook) from the folder it starts in. Started in `jobs/` or in a parent folder, it would find the skill but not the rules.
- **`scc doctor`** checks this setup: the rules and the guard registered (with `onFailure`), the hook file as the kit wrote it, hooks not switched off (`disableAllHooks`), and for `/restricted/` projects the read denials. The rules the kit added are listed in `.claude/.scc-kit.json`; `scc init` removes or changes only those, never your own.
- **What this does and doesn't guarantee:** the rules and the hook see the command line, not what a program does when it runs. Code Claude writes, such as a spec or a script it then runs, could still reach the SCC through an open SSH session. Treat the permissions as guard rails; review what Claude asks to run, and for repositories you don't trust, use Claude Code's [sandbox](https://code.claude.com/docs/en/sandboxing) or keep the SSH session closed while it works.
- **Confidential data:** with `remote_dir` under `/restricted/`, Claude Code is denied reading the fetched folders (`fetch_dirs`: `results/` and `logs/` by default), since they may hold that data and whatever Claude reads goes to the model provider. This switches on or off at once when `scc config set remote_dir` (or `fetch_dirs`) changes. The denials cover Claude's file tools and simple shell reads (`cat`, `head`), not a script that opens the files: a guard rail, like the rest. The cost: Claude can't size the next job from your outputs or debug from logs without you pasting what it may see.
- **Typical use:** Claude writes `jobs/NAME.py`, asks to run `scc new` and `scc preview`, and tells you the script is ready. You review it and submit.
- **Windows-opened folders:** Claude reads `.scc/status.txt` for job status.

## Upgrading

Installs come from a release's wheel, so nothing changes until you choose a newer release from the [Releases](https://github.com/Keenan-Wood/scc-kit/releases) page:
```bash
uv tool install --force https://github.com/Keenan-Wood/scc-kit/releases/download/vX.Y.Z/scc_kit-X.Y.Z-py3-none-any.whl
scc extension install          # the matching extension (VS Code also offers this when they differ)
scc init                       # in each project: refreshes the scc-jobs skill, the guard hook and the permissions
```
Commands print a one-line reminder in projects whose kit files are older than the command.

## Migrating from scc-install

Projects set up by the old `scc-install` have `tools/scc.conf` and copies of the kit in `tools/`. Run `scc init` there once their jobs have finished; it refuses while an old-style watcher is running. It:
- **settings:** moves the `scc.conf` settings into your defaults (lab-wide values, only those not set there yet) and the project's settings;
- **old kit files:** moves the kit's files from `tools/` (with their `.bak` copies) and `scc-status/` to `.scc/old-kit/`, and keeps your own files in `tools/`;
- **tasks:** removes the kit's tasks and inputs from `.vscode/tasks.json` and keeps yours;
- **Claude:** swaps the old Claude permissions for new ones, and replaces CLAUDE.md's `## SCC batch jobs` section with the one-sentence pointer;
- **job scripts:** offers to rewrite job scripts that use `tools/scc_pool.py` to `"$SCC_KIT/scc_pool.py"`.

The job record (`.scc/jobs.json`) carries over unchanged. The old status bar extension is replaced by `scc extension install`; it has the same id. After migrating, check two things in VS Code:
- **The extension:** `scc init` updates it. If its last line says the extension wasn't installed, run `scc extension install`, or install it by hand (`scc extension build --out /mnt/c/Users/YOU/Downloads`, then in VS Code: Extensions view > ... > **Install from VSIX…**). Then **Developer: Reload Window**. Until then VS Code runs the old extension, which has none of the new commands: no cloud button, no Ctrl+Alt+S, no status bar item. `scc doctor` reports an old extension as a problem.
- **Your own keybindings:** bindings in your VS Code `keybindings.json` that run the old `SCC: …` tasks stop working with the migration, and they override the extension's Ctrl+Alt+S. Remove them (**Preferences: Open Keyboard Shortcuts (JSON)**). `scc init` and `scc doctor` name any they find; the kit never edits that file.

## Help from BU Research Computing

The kit only prepares, submits and follows jobs. For the SCC itself (accounts and projects, quotas, software and modules, queues and limits, data rules), go to BU Research Computing Services:
- [Research computing support](https://www.bu.edu/tech/support/research/): documentation for the SCC, including running jobs, GPU computing and file storage.
- [Tutorial videos and guides](https://www.bu.edu/tech/support/research/training-consulting/rcs-tutorial-videos-and-third-party-tutorials/): RCS tutorials and recommended third-party ones, from Linux basics to batch jobs.
- **Email** [help@scc.bu.edu](mailto:help@scc.bu.edu) for questions and problems with the cluster. Include the job ID and the log (`logs/`) when a job is involved.

Problems with the kit itself (the `scc` command or the extension) go to this repository's [issues](https://github.com/Keenan-Wood/scc-kit/issues), not to Research Computing.

## Developing the kit

```
src/scc_kit/       the package: cli, config, init, jobgen (Job specs), newjob (scc new), jobs (record,
                   watcher), pool (worker pool), run (call runner), doctor, vsix; data/ holds the bash
                   engine, the dashboard, templates and examples
vscode/            the extension (plain JavaScript, no build step); test/ has unit and integration tests
tests/             pytest suite
hatch_build.py     packages vscode/ into the wheel as scc_kit/data/scc-jobs.vsix
```
- **Tests**, in WSL, on Linux or on a Mac, from the repo root:
  - `uv run --group dev python -m pytest`;
  - `node vscode/test/model.test.js`;
  - the VS Code integration test: `node vscode/test/run-local.js` runs it in the VS Code installed on your computer (see the header of `vscode/test/integration.js`).
- **Continuous integration:** on every push and pull request: pytest (Python 3.11 and 3.13), mypy, the extension's unit tests and `tsc --checkJs`, ruff, shellcheck (every level), actionlint, zizmor, a Windows job, the VS Code integration test, a macOS job (macOS 15 and the newest, with macOS's own `/bin/bash` 3.2 and BSD tools), and the VS Code integration test on macOS. The Python dev tools are locked in `uv.lock`, and the other tools pinned to exact versions.
- **Building:** `uv build`.
- **Releasing:** set `__version__` in `src/scc_kit/__init__.py`, add a CHANGELOG entry, update the version in the install lines of the README and of the walkthrough's `install-*.md` pages (`…/download/vX.Y.Z/scc_kit-X.Y.Z-py3-none-any.whl`; a test checks them), tag `vX.Y.Z` and push. The release workflow tests and builds with a read-only token, then a second job attests the files' provenance and publishes the release with the wheel, the source archive, the VSIX and `SHA256SUMS`.
- **The install source** is the release's wheel, `https://github.com/Keenan-Wood/scc-kit/releases/download/v<version>/scc_kit-<version>-py3-none-any.whl`: `INSTALL_SOURCE` in `src/scc_kit/__init__.py`, and the extension's default when `scc.installSource` is empty. It needs no git, it is the file the release workflow attests, and installs never follow the default branch. (Installing from git, `uv tool install git+https://github.com/Keenan-Wood/scc-kit@v<version>`, works too.)
- **Workflow actions** are pinned to commit SHAs (the tag in a comment); Dependabot proposes updates to them and to `uv.lock`, after a week's cooldown.
- **Checking a download:** `gh attestation verify scc_kit-X.Y.Z-py3-none-any.whl --repo Keenan-Wood/scc-kit` (likewise the VSIX) shows it was built by this repository's release workflow from the tagged commit.
- **The extension's ID** is `local.scc-status`, from the old SCC Status extension it replaced: keeping the ID makes `scc extension install` update that install in place instead of adding a second extension. Its display name is SCC Jobs. It isn't on the Marketplace, so the `local` publisher is never shown to anyone.

## License

[MIT](LICENSE).
