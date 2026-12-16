# Install the scc command

The kit runs inside WSL, because it needs `ssh`, `rsync` and one shared SSH session. In a **WSL terminal**:

```bash
sudo apt install openssh-client rsync          # once, if missing
curl -LsSf https://astral.sh/uv/install.sh | sh # uv, once
uv tool install git+https://github.com/Keenan-Wood/scc-kit@v1.1.1
scc extension install                           # this extension, matching the command
```

`uv tool install` gives `scc` its own environment. To upgrade later, run it again with `--force` and a newer release tag (see the Releases page on GitHub).
The **Install** link opens a WSL terminal with these commands typed in; press Enter to run them.
