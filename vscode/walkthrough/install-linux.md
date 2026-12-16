# Install the scc command (Linux)

The kit needs `ssh`, `rsync` and uv. Install the first two with your distribution's package manager:

| Distribution | Command |
|---|---|
| Debian, Ubuntu | `sudo apt install openssh-client rsync` |
| Fedora, RHEL | `sudo dnf install openssh-clients rsync` |
| Arch | `sudo pacman -S openssh rsync` |
| openSUSE | `sudo zypper install openssh rsync` |

Then, in a terminal:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh # uv, once; then open a new terminal
uv tool install https://github.com/Keenan-Wood/scc-kit/releases/download/v1.2.1/scc_kit-1.2.1-py3-none-any.whl
scc extension install                           # this extension, matching the command
```

The **Install** link opens a terminal with the last commands typed in; press Enter to run them. Use VS Code from Microsoft's `.deb` or `.rpm`, or the Snap: the Flatpak's sandbox hides your `ssh` and `rsync` from the extension. If VS Code doesn't find `scc` afterwards, set **scc.cliPath** to `/home/you/.local/bin/scc`.

`uv tool install` gives `scc` its own environment. To upgrade later, run it again with `--force` and a newer release's wheel (see the Releases page on GitHub).
