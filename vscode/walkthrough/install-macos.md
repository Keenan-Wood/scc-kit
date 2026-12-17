# Install the scc command (macOS, preview)

The kit needs `ssh` (macOS has it), rsync 3 and uv. Apple's own rsync can't do what the kit needs, so it comes from [Homebrew](https://brew.sh): install Homebrew first if you haven't (it also installs Apple's command line tools). Then, in a terminal:

```bash
brew install rsync                              # rsync 3; the kit finds it even where Apple's comes first
curl -LsSf https://astral.sh/uv/install.sh | sh # uv, once; then open a new terminal
uv tool install https://github.com/Keenan-Wood/scc-kit/releases/download/v1.3.2/scc_kit-1.3.2-py3-none-any.whl
scc extension install                           # this extension, matching the command
```

The **Install** link opens a terminal with these commands typed in (Homebrew must be there already); press Enter to run them. `scc extension install` uses VS Code's `code` command: if it isn't found, run **Shell Command: Install 'code' command in PATH** from the Command Palette. If VS Code doesn't find `scc` afterwards, set **scc.cliPath** to `/Users/you/.local/bin/scc`.

macOS support is a preview: `scc doctor` checks the setup, and problems are welcome as GitHub issues. Keep projects with `/restricted/` data out of iCloud Drive, and out of Desktop and Documents if iCloud syncs them.

`uv tool install` gives `scc` its own environment. To upgrade later, run it again with `--force` and a newer release's wheel (see the Releases page on GitHub).
