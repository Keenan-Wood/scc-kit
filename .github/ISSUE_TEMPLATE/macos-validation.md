---
name: macOS validation
about: Results of trying scc-kit on a Mac (docs/macos-testing.md)
title: "macOS validation: macOS VERSION, Apple Silicon or Intel"
labels: macos
---

<!-- The steps are in docs/macos-testing.md. Tick what passed; for anything else, paste what it printed. -->

**Mac:** <!-- sw_vers output; Apple Silicon or Intel -->
**Versions:** <!-- scc --version; bash --version | head -1; echo $SHELL -->

- [ ] 1. `scc doctor` with Apple's rsync: ✗ with the brew hint; after `brew install rsync`: ✓, bash 3.2.57 and Homebrew's rsync
- [ ] 2. `scc preview`: "not uploaded (local Python envs): venv"; no `.DS_Store` in the upload set
- [ ] 3. `scc session`, `scc queue`, `scc fetch`: one login; no "not responding"
- [ ] 4. Submit from VS Code (Control+Option+S): picker, upload, qsub, tracked, watcher started
- [ ] 5. Lid closed ten minutes: asked to log in; Open Session caught up
- [ ] 6. Job finished: fetched into results/ and logs/; the dashboard opened in the browser
- [ ] 7. Cancel: qdel, recorded, logs fetched
- [ ] 8. Claude Code: `ssh -G scc`, `scc submit --help`, `/opt/homebrew/bin/rsync --version` all blocked by the guard
- [ ] 9. Guard timing on 60 KB: ____ s (under 10)
- [ ] 10. `/restricted/` project in ~/Documents: iCloud warning in `scc doctor`
- [ ] 11. `rsync --version` (first lines, iconv listed?):
- [ ] 12. Post-quantum notice on the first `scc session` (macOS 26.3+)? yes / no

**What each step printed, where it didn't pass:**

```
```

**Anything else that surprised you:**
