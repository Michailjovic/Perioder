"""Tests for tools/release.py - what may and may not go out."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("release", ROOT / "tools" / "release.py")
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

CHANGELOG = """# Changelog

## [1.1.0b1] - 2026-02-01

- beta

## [1.0.0] - 2026-01-01

### Added

- first

## [0.9.0] - 2025-12-01
"""


def test_section_ends_at_the_next_version():
    assert release.changelog_section(CHANGELOG, "1.0.0") == (
        "## [1.0.0] - 2026-01-01\n\n### Added\n\n- first\n"
    )


@pytest.mark.parametrize("version", ["1.1.0", "1x0.0", "0.9.0"])
def test_missing_or_empty_section_is_refused(version):
    with pytest.raises(release.ReleaseError):
        release.changelog_section(CHANGELOG, version)


def test_versions_sort_numerically_and_prereleases_first():
    versions = ["0.9.9", "0.10.0a2", "0.10.0b1", "0.10.0b10", "0.10.0rc1", "0.10.0", "0.10.1"]
    assert max(versions, key=release.sort_key) == "0.10.1"
    keys = [release.sort_key(version) for version in versions]
    assert keys == sorted(keys)


@pytest.mark.parametrize("version", ["1.0", "v1.0.0", "1.0.0-beta", "1.0.0b", ""])
def test_malformed_version_is_refused(version):
    with pytest.raises(release.ReleaseError):
        release.sort_key(version)


def test_only_a_newer_version_may_go_out():
    # v0.9.7.1 is a real tag here that does not follow the format.
    tags = ["v0.9.0", "v0.9.7.1", "v0.11.0", "something-else"]
    release.check_order("0.12.0", tags)
    release.check_order("0.12.0b1", tags)
    for version in ("0.11.0", "0.10.4", "0.11.0rc1"):
        with pytest.raises(release.ReleaseError):
            release.check_order(version, tags)


def test_the_version_in_the_manifest_has_release_notes():
    version = release.json.loads(release.MANIFEST.read_text(encoding="utf-8"))["version"]
    release.sort_key(version)
    assert release.changelog_section(release.CHANGELOG.read_text(encoding="utf-8"), version)
