"""tools/next_version.sh and tools/release.sh, run against a scratch repository and a gh and uv that record their
calls."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def repo_with_tags(path: Path, *tags: str) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                    "--allow-empty", "-m", "x"], check=True)
    for tag in tags:
        subprocess.run(["git", "-C", str(path), "tag", tag], check=True)
    return path


def next_version(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([TOOLS / "next_version.sh", *args], cwd=repo, capture_output=True, text=True)


def test_next_version_is_the_highest_tag_by_version_plus_one_patch(tmp_path):
    repo = repo_with_tags(tmp_path, "v0.9.3", "v0.10.1", "v0.4.0")
    assert next_version(repo).stdout.strip() == "v0.10.2"


def test_latest_is_the_highest_release_tag(tmp_path):
    repo = repo_with_tags(tmp_path, "v0.9.3", "v0.10.1", "v0.4.0", "data-2026")
    assert next_version(repo, "--latest").stdout.strip() == "v0.10.1"


def test_next_version_without_a_tag_fails(tmp_path):
    for args in ((), ("--latest",)):
        out = next_version(repo_with_tags(tmp_path / str(len(args))), *args)
        assert out.returncode == 1 and "no release tag to follow" in out.stderr


def run_release(tmp_path: Path, release: str, *args: str) -> list[str]:
    """Run tools/release.sh v1.2.3 [args] with a uv that writes two assets, their SHA256SUMS and a file an older build
    left in dist/, and a gh that records its calls and answers as if the release were `release`: "none",
    "published" or "draft". Returns gh's calls."""
    repo, bin_dir = tmp_path / "repo", tmp_path / "bin"
    (repo / "tools").mkdir(parents=True)
    bin_dir.mkdir()
    shutil.copy(TOOLS / "release.sh", repo / "tools" / "release.sh")
    (bin_dir / "uv").write_text("""#!/usr/bin/env bash
mkdir -p dist && touch dist/AllSets.json dist/AllSets.json.gz dist/Old.json
printf '%s  AllSets.json\\n%s  AllSets.json.gz\\n' 1111 2222 > dist/SHA256SUMS
""")
    (bin_dir / "gh").write_text(f"""#!/usr/bin/env bash
echo "$*" >> {tmp_path}/gh.log
if [ "$1 $2" = "release view" ]; then
    [ {release} != none ] || exit 1
    case "$*" in *isDraft*) [ {release} = draft ] && echo true || echo false ;; esac
fi
""")
    for tool in ("uv", "gh"):
        (bin_dir / tool).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    subprocess.run([repo / "tools" / "release.sh", "v1.2.3", *args], cwd=tmp_path, env=env, check=True)
    return (tmp_path / "gh.log").read_text().splitlines()


def test_a_new_version_is_created_at_its_commit_with_every_asset_sha256sums_lists(tmp_path):
    calls = run_release(tmp_path, "none", "abc123")
    assert calls[-1] == ("release create v1.2.3 dist/SHA256SUMS dist/AllSets.json dist/AllSets.json.gz "
                         "--generate-notes --target abc123")


def test_a_published_release_gets_its_files_and_stays_as_it_is(tmp_path):
    calls = run_release(tmp_path, "published", "abc123")
    assert "release upload v1.2.3 dist/SHA256SUMS dist/AllSets.json dist/AllSets.json.gz --clobber" in calls
    assert not any(c.startswith(("release edit", "release create")) for c in calls)


def test_a_draft_a_killed_job_left_is_published_at_the_commit_once_its_files_are_on(tmp_path):
    calls = run_release(tmp_path, "draft", "abc123")
    upload = next(i for i, c in enumerate(calls) if c.startswith("release upload"))
    assert calls[upload + 1:] == ["release view v1.2.3 --json isDraft --jq .isDraft",
                                  "release edit v1.2.3 --draft=false --target abc123 --latest"]


def test_a_draft_is_left_alone_when_no_commit_is_given(tmp_path):
    # tools/release.sh v1.2.3 alone is a pushed tag or a release published in the UI: not a draft this script left.
    calls = run_release(tmp_path, "draft")
    assert not any(c.startswith("release edit") for c in calls)
