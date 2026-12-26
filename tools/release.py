#!/usr/bin/env python3
"""Release the version that is in manifest.json - see .github/workflows/release.yml.

    python3 tools/release.py check     is this version ready to go out? (changes nothing)
    python3 tools/release.py publish   create the tag and the GitHub release

`check` runs anywhere, so it can be tried locally before pushing. `publish`
needs the `gh` CLI and a token, which the workflow provides.

The release text is this version's section of CHANGELOG.md, heading included -
the shape every release so far has had. Standard library only: it runs before
anything is installed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "custom_components" / "perioder" / "manifest.json"
CHANGELOG = ROOT / "CHANGELOG.md"

# 1.2.3, or 1.2.3a1 / 1.2.3b1 / 1.2.3rc1 for a pre-release.
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")


class ReleaseError(Exception):
    """A reason not to release, worded for the person who clicked the button."""


def sort_key(version: str) -> tuple:
    """Order versions; a pre-release sorts below its final version."""
    match = VERSION.fullmatch(version)
    if match is None:
        raise ReleaseError(f"'{version}' is not a version like 1.2.3 or 1.2.3b1")
    major, minor, patch, stage, number = match.groups()
    # "a" < "b" < "rc" < "~" happens to be the right order.
    return int(major), int(minor), int(patch), stage or "~", int(number or 0)


def is_prerelease(version: str) -> bool:
    return VERSION.fullmatch(version).group(4) is not None


def changelog_section(text: str, version: str) -> str:
    """This version's section, from its heading to the next version's."""
    match = re.search(
        rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}[ \t]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S
    )
    if match is None:
        raise ReleaseError(f"CHANGELOG.md has no '## [{version}] - YYYY-MM-DD' section")
    if not match.group(1).strip():
        raise ReleaseError(f"The CHANGELOG.md section for {version} is empty")
    return match.group(0).strip() + "\n"


def check_order(version: str, tags: list[str]) -> None:
    """The version must be new, and newer than everything released."""
    released = [tag[1:] for tag in tags if tag.startswith("v") and VERSION.fullmatch(tag[1:])]
    if version in released:
        raise ReleaseError(f"v{version} is already released - raise the version in manifest.json")
    newest = max(released, key=sort_key, default=None)
    if newest is not None and sort_key(version) < sort_key(newest):
        raise ReleaseError(f"{version} is older than the released v{newest}")


def remote_tags() -> list[str]:
    """Tags on GitHub, not local ones: the workflow's checkout has none."""
    result = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", "origin"], cwd=ROOT, check=True, capture_output=True, text=True
    )
    return [line.rsplit("refs/tags/", 1)[1] for line in result.stdout.splitlines()]


def prepare() -> tuple[str, str]:
    version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
    sort_key(version)
    notes = changelog_section(CHANGELOG.read_text(encoding="utf-8"), version)
    check_order(version, remote_tags())
    return version, notes


def publish(version: str, notes: str) -> None:
    # One call creates both the tag and the release, so a failure cannot leave
    # a tag without a release behind. --target pins the commit that was tested,
    # even if something was pushed in the meantime.
    command = [
        "gh", "release", "create", f"v{version}",
        "--target", os.environ["GITHUB_SHA"],
        "--title", f"v{version}",
        "--notes-file", "-",
    ]  # fmt: skip
    if is_prerelease(version):
        command.append("--prerelease")
    subprocess.run(command, cwd=ROOT, check=True, input=notes, text=True, encoding="utf-8")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("check", "publish"):
        print(__doc__)
        return 2
    try:
        version, notes = prepare()
    except ReleaseError as err:
        # "::error::" puts it on the run's summary page instead of deep in a log.
        print(f"::error::{err}" if os.environ.get("GITHUB_ACTIONS") else f"Not ready: {err}")
        return 1
    if argv[1] == "check":
        kind = "pre-release" if is_prerelease(version) else "release"
        print(f"v{version} is ready to go out as a {kind}. Release notes:\n\n{notes}")
    else:
        publish(version, notes)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
