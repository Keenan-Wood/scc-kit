"""The scc-jobs Claude Code skill (data/skill/scc-jobs): frontmatter, links, examples, init."""
import re
import shutil
from pathlib import Path

import pytest

from scc_kit import __version__, config, jobgen

SKILL = Path(jobgen.__file__).resolve().parent / "data" / "skill" / "scc-jobs"


def frontmatter(text):
    """Top-level `key: value` lines of the YAML frontmatter (enough for these checks)."""
    assert text.startswith("---\n"), "the opening --- must be the first line"
    block = text[4:text.index("\n---\n", 4)]
    out = {}
    for line in block.splitlines():
        m = re.match(r"^([a-z][a-z_-]*):\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"')
    return out, text[text.index("\n---\n", 4) + 5:]


def test_frontmatter_follows_the_skills_rules():
    fm, body = frontmatter((SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert fm["name"] == "scc-jobs" == SKILL.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fm["name"])
    listing = fm["description"] + " " + fm.get("when_to_use", "")
    assert len(listing) <= 1536 and fm["description"].startswith("Prepare, check and explain batch jobs")
    assert "allowed-tools" not in fm          # the skill grants nothing: scc new/preview still ask
    assert len((SKILL / "SKILL.md").read_text(encoding="utf-8").splitlines()) < 500
    assert "Never run ssh" in body and "scc-guard.sh" in body


def anchor(heading: str) -> str:
    """A Markdown heading's anchor, as GitHub and VS Code make it."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_every_linked_file_exists_and_no_placeholders_are_left():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)]+)\)", text)
    assert links
    links = [ln.split("#")[0] for ln in links]
    for link in links:
        assert (SKILL / link).exists(), link
    for f in SKILL.rglob("*.md"):                       # links with #anchors, in every file
        for target, frag in re.findall(r"\]\(([^)#]*)#([^)]+)\)", f.read_text(encoding="utf-8")):
            doc = (f.parent / target) if target else f
            heads = re.findall(r"^#+ (.+)$", doc.read_text(encoding="utf-8"), re.MULTILINE)
            assert frag in {anchor(h) for h in heads}, (f.name, target, frag)
    for f in SKILL.rglob("*"):
        if f.is_file() and f.name != "SKILL.md":
            assert "@@" not in f.read_text(encoding="utf-8"), f
    refs = {f.name for f in (SKILL / "reference").iterdir()}
    assert refs <= {Path(ln).name for ln in links}, "every reference file is named in SKILL.md"


@pytest.mark.parametrize("name,kind", [("cpu_sweep", "array"), ("uneven_pool", "pool"), ("gpu_train", "pool")])
def test_examples_are_specs_scc_new_accepts(tmp_path, name, kind):
    (tmp_path / "jobs").mkdir()
    spec = tmp_path / "jobs" / f"{name}.py"
    shutil.copy(SKILL / "examples" / f"{name}.py", spec)
    cfg = config.load(None, env={})
    cfg.values["project"] = "lab"
    jobs = jobgen.load_spec(spec, tmp_path)
    assert len(jobs) == 1 and jobs[0].name == name
    assert jobgen.make_plan(jobs[0], cfg).kind == kind


def test_init_installs_updates_and_prunes_the_skill(proj, scc):
    dest = proj / ".claude" / "skills" / "scc-jobs"
    assert f'scc-kit: "{__version__}"' in (dest / "SKILL.md").read_text(encoding="utf-8")
    assert (dest / "reference" / "gpu.md").is_file() and (dest / "examples" / "cpu_sweep.py").is_file()
    (dest / "reference" / "gpu.md").write_text("edited\n")              # kit-owned: restored
    (dest / "reference" / "retired.md").write_text("from an old kit\n")  # no longer shipped: removed
    r = scc(proj, "init", "--yes", "--extension", "no")
    assert "scc-jobs/: updated" in r.stdout.replace("  ", " ") or "updated" in r.stdout
    assert (dest / "reference" / "gpu.md").read_text(encoding="utf-8") != "edited\n"
    assert not (dest / "reference" / "retired.md").exists()
    r = scc(proj, "init", "--yes", "--extension", "no")
    assert "0 change(s)" in r.stdout


def test_nothing_points_at_the_retired_scc_md():
    """U2-1: the guard's message and the walkthrough named .claude/scc.md, which init removes."""
    root = SKILL.parents[3].parent                       # the repository (or the installed package)
    texts = [SKILL.parent.parent / "templates" / "scc-guard.sh", *SKILL.rglob("*.md")]
    walk = root / "vscode" / "walkthrough"
    if walk.is_dir():
        texts += sorted(walk.glob("*.md"))
    for f in texts:
        assert ".claude/scc.md" not in f.read_text(encoding="utf-8"), f


def test_a_1_0_project_moves_from_scc_md_to_the_skill(proj, scc):
    """1.0.x wrote .claude/scc.md and a CLAUDE.md pointer to it: init replaces both."""
    claude = proj / ".claude"
    shutil.rmtree(claude / "skills")
    (claude / "scc.md").write_text("<!-- scc-kit 1.0.0: written by `scc init` -->\n# old rules\n")
    md = proj / "CLAUDE.md"
    md.write_text("# P\n\n## SCC batch jobs\n\nSCC batch jobs: read `.claude/scc.md` first.\n")
    r = scc(proj, "doctor", check=False)
    assert "project files from scc-kit 1.0.0" in r.stdout, r.stdout     # older kit files noticed
    scc(proj, "init", "--yes", "--extension", "no")
    assert not (claude / "scc.md").exists() and (claude / "skills" / "scc-jobs" / "SKILL.md").is_file()
    text = md.read_text(encoding="utf-8")
    assert "scc-jobs" in text and ".claude/scc.md" not in text and text.count("## SCC batch jobs") == 1
