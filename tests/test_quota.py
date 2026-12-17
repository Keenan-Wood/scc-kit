"""remote_dir's places, the job's results estimate (# SCC-RESULTS) and the quota check's reading
of BU's pquota and quota -s (scc_kit/quota.py). No SCC contact: outputs are samples in BU's format."""
import re
from pathlib import Path

import pytest

from scc_kit import config, jobgen, quota

GB = 1024 ** 3

# pquota -u PROJECT, as BU documents it (projects' rows, then their users' rows, indented)
PQUOTA = """\
                                quota      quota      usage      usage
project space                    (GB)    (files)       (GB)    (files)
----------------------------- ------- ---------- ---------- ----------
/project/lab                      200    6553600      12.50      41000
     me                                                12.50      41000
/projectnb/lab                    800   26214400     790.00     120000
     me                                               400.00      60000
     15407                                            390.00      60000
/rprojectnb/lab                   100    1638400      10.00    1600000
"""
HOME = """\
Home Directory Usage and Quota:
Name       GB    quota    limit in_doubt    grace |    files    quota    limit in_doubt    grace
me      4.50000   10.0     11.0      0.0     none |    51234  200,000  200,000        0     none
"""


@pytest.mark.parametrize("text,size", [
    ("2G", 2 * GB), ("~2 GB", 2 * GB), ("500M", 500 * 1024 ** 2), ("1.5TiB", int(1.5 * 1024 ** 4)),
    ("300k", 300 * 1024), ("700B", 700), ("2", None), ("lots", None), ("2X", None), ("", None),
    ("2\nG", None), ("~\n2G", None), ("9" * 400 + "G", None),       # one line; no overflow
])
def test_sizes(text, size):
    assert quota.parse_size(text) == size


@pytest.mark.parametrize("rd,ok,restricted", [
    ("/projectnb/lab/me/p", True, False), ("/project/lab/p", True, False),
    ("/projectnb2/lab/p", True, False), ("/projectnb3/lab/p", True, False),
    ("/restricted/projectnb/lab/p", True, True), ("/rproject/lab/p", True, True),
    ("/rprojectnb/lab/p", True, True), ("/rprojectnb2/lab/p", True, True),
    ("/usr3/graduate/me/p", True, False), ("/usr/x/p", True, False), ("/usr4/course/me", True, False),
    ("/ad/eng/users/me/p", True, False),
    ("/usr5/me/p", False, False), ("/home/me/p", False, False), ("/projectnb4/lab", False, False),
    ("/rprojectnb3/lab", False, False), ("/scratch/me", False, False), ("/projectnb", False, False),
    ("/usr3/../etc", False, False), ("/ad/me//p", False, False),
])
def test_remote_dir_places(rd, ok, restricted):
    assert (config.check("remote_dir", rd) is None) == ok, config.check("remote_dir", rd)
    assert config.is_restricted(rd) == restricted


def test_the_engine_allows_the_same_places_as_the_settings():
    engine = (Path(config.__file__).parent / "data" / "engine" / "scc-submit").read_text(encoding="utf-8")
    m = re.search(r"\[\[ \$1 =~ \^/\(([^)]*)\)/", engine)
    assert m and set(m.group(1).split("|")) == set(config.REMOTE_ROOTS)
    assert set(config.RESTRICTED_ROOTS) <= set(config.REMOTE_ROOTS)


@pytest.mark.parametrize("rd,name", [
    ("/projectnb/lab/me/p", "lab"), ("/project/lab", "lab"), ("/projectnb2/other/x", "other"),
    ("/restricted/projectnb/lab/me", "lab"), ("/rprojectnb/lab/me", "lab"),
    ("/usr3/graduate/me/p", ""), ("/ad/eng/me", ""), ("/restricted", ""),
])
def test_the_project_pquota_is_asked_about(rd, name):
    assert quota.project_name(rd) == name


def test_the_space_holding_remote_dir_and_its_free_room():
    lines, rc = quota.report("/project/lab/me/p", "## pquota\n" + PQUOTA, 1 * GB, 2 * GB)
    assert rc == 0 and lines == [" quota: /project/lab: 187.5 GB free of 200.0 GB; "
                                 "this job: up to 1.0 GB upload + ~2.0 GB results"]
    # /projectnb/lab has 10 GB left: 4 GB of upload and 8 GB of results may not fit
    lines, rc = quota.report("/projectnb/lab/me/p", "## pquota\n" + PQUOTA, 4 * GB, 8 * GB)
    assert rc == 3 and "10.0 GB free of 800.0 GB" in lines[0]
    assert lines[1].startswith("! quota: this job's upload (up to 4.0 GB") and "~8.0 GB" in lines[1]
    # no estimate: the upload alone is compared, and the line says the estimate is missing
    lines, rc = quota.report("/projectnb/lab/me/p", "## pquota\n" + PQUOTA, 1 * GB, None)
    assert rc == 0 and "results not estimated (# SCC-RESULTS)" in lines[0] and len(lines) == 1


def test_restricted_spaces_are_the_rproject_rows():
    for rd in ("/restricted/projectnb/lab/me", "/rprojectnb/lab/me"):
        lines, rc = quota.report(rd, "## pquota\n" + PQUOTA, 0, 1 * GB)
        assert rc == 0 and lines[0].startswith(" quota: /rprojectnb/lab: 90.0 GB free"), lines
        # 1.6 million of 1,638,400 files: the file count is near its quota too
        assert lines[1].startswith("! quota: /rprojectnb/lab holds 1600000 of its 1638400 files"), lines


def test_home_directories_use_quota_s():
    lines, rc = quota.report("/usr3/graduate/me/p", "## home\n" + HOME, 1 * GB, 4 * GB)
    assert rc == 0 and lines == [" quota: your home directory: 5.5 GB free of 10.0 GB; "
                                 "this job: up to 1.0 GB upload + ~4.0 GB results"]
    lines, rc = quota.report("/usr3/graduate/me/p", "## home\n" + HOME, 1 * GB, 6 * GB)
    assert rc == 3


@pytest.mark.parametrize("text,rc,why", [
    ("", 4, "the SCC didn't answer"),
    ("Last login: ...\n", 4, "the SCC didn't answer"),
    ("## other\n", 0, "neither in a project space nor in your home directory"),
    ("## pquota\npquota: command not found\n", 0, "no quota for"),
    ("## pquota\n" + PQUOTA.replace("/projectnb/lab ", "/projectnb/abc "), 0, "no quota for"),
    ("## home\nquota: error\n", 0, "no quota for"),
])
def test_what_it_cant_read_is_not_checked(text, rc, why):
    lines, got = quota.report("/projectnb/lab/me/p", text, 1, 1)
    assert got == rc and len(lines) == 1 and lines[0].startswith(" quota: not checked") and why in lines[0]


def test_the_scripts_results_estimate(tmp_path):
    s = tmp_path / "job.sh"
    s.write_text("#!/bin/bash -l\n# SUMMARY: x\n#$ -cwd\necho hi\n")
    assert quota.script_results(s) is None
    s.write_text("#!/bin/bash -l\n## SCC-RESULTS: 9G   # off\n# SCC-RESULTS: ~2.5G  # 50 npz files\n")
    assert quota.script_results(s) == int(2.5 * GB)
    s.write_text("# SCC-RESULTS: big\n")
    with pytest.raises(ValueError, match="expected a size"):
        quota.script_results(s)
    s.write_text("# SCC-RESULTS: 1G\n# SCC-RESULTS: 2G\n")
    with pytest.raises(ValueError, match="more than one"):
        quota.script_results(s)
    assert quota.main(["results", str(s)]) == 2


def test_specs_carry_the_estimate_into_the_script():
    with pytest.raises(jobgen.SpecError, match="results="):
        jobgen.Job("bad", minutes=5, results="lots")
    job = jobgen.Job("est", minutes=5, results="2G")
    job.run("python x.py")
    assert job.results == "2G"
    assert jobgen.pilot_job(job).results is None          # a few calls: the estimate doesn't apply
    jobgen._REGISTRY.clear()
