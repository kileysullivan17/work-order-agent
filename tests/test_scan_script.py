"""scripts/scan.sh, run against a stand-in scanner so it can be tested anywhere."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCAN = Path(__file__).parent.parent / "scripts" / "scan.sh"

# Exits 1 when the file holds the stand-in withheld word, like the real scanner on a hit.
SCANNER = """
import sys
text = open(sys.argv[2]).read()
if "CRASH" in text:
    raise RuntimeError("the scanner broke")
if "WITHHELD" in text:
    print("HIT")
    sys.exit(1)
print("0 hits")
"""


@pytest.fixture
def repo(tmp_path):
    """A small repository holding the script, clean files, and a stand-in scanner beside it."""
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(SCAN, root / "scripts" / "scan.sh")
    (root / "data").mkdir()
    (root / "data" / "campaign.json").write_text('{"note": "clean"}\n')
    (root / "README.md").write_text("clean\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (tmp_path / "scanner.py").write_text(SCANNER)
    (tmp_path / "archive").mkdir()
    return root


def scan(repo: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    settings = {
        "SCAN_SCRIPT": str(repo.parent / "scanner.py"),
        "SCAN_ARCHIVE": str(repo.parent / "archive"),
    }
    return subprocess.run(
        ["bash", str(repo / "scripts" / "scan.sh"), *args],
        env=os.environ | settings | env,
        capture_output=True,
        text=True,
    )


def test_a_clean_repository_passes_and_says_how_many_files_it_read(repo):
    result = scan(repo)
    assert result.returncode == 0, result.stderr
    assert "0 with a hit" in result.stdout


@pytest.mark.parametrize(
    "place",
    [
        "src/work_order_agent/agent/prompts.py",
        "src/work_order_agent/web/templates/page.html",
        "eval/cases.yaml",
        "tests/api/conftest.py",
        "docs/case-study.md",
        "data/guidance/owner.json",
    ],
)
def test_a_withheld_word_is_found_wherever_the_plan_puts_text(repo, place):
    path = repo / place
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("some WITHHELD wording\n")
    result = scan(repo)
    assert result.returncode == 1
    assert f"hit: {place}" in result.stdout
    assert "1 with a hit" in result.stdout


def test_the_scanners_own_output_is_kept_out_of_the_log_unless_asked_for(repo):
    (repo / "data" / "campaign.json").write_text("WITHHELD\n")
    assert "HIT" not in scan(repo).stdout
    assert "HIT" in scan(repo, "--show").stdout


def test_a_scanner_that_breaks_is_not_reported_as_clean(repo):
    (repo / "README.md").write_text("CRASH\n")
    result = scan(repo)
    assert result.returncode == 2
    assert "0 with a hit" not in result.stdout


def test_without_the_scanner_it_says_it_cannot_run(repo):
    assert scan(repo, SCAN_SCRIPT=str(repo / "nowhere.py")).returncode == 2


def test_an_argument_it_does_not_know_is_refused(repo):
    assert scan(repo, "--shwo").returncode == 2


def test_ignored_files_and_the_lock_file_are_left_out(repo):
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_text("WITHHELD\n")
    (repo / "uv.lock").write_text("WITHHELD\n")
    assert scan(repo).returncode == 0
