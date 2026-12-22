"""Workspace browser: path safety, read-only rules, revisions and quotas."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from nexus_core.sandbox import SandboxError
from nexus_sandbox.workspace_browser import WorkspaceBrowser


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    return root


def browser(root: Path, quota: int = 1024 * 1024) -> WorkspaceBrowser:
    return WorkspaceBrowser(root, quota_bytes=quota)


def test_listing_shows_managed_directories_but_marks_them_read_only(workspace):
    for name in ("sessions", "home", "skills", "data", "tmp", "project"):
        (workspace / name).mkdir()
    (workspace / "project" / "plan.txt").write_text("plan", encoding="utf-8")

    root = browser(workspace).list("/")
    by_name = {entry.name: entry for entry in root.entries}
    assert set(by_name) == {"sessions", "home", "skills", "data", "tmp", "project"}
    for name in ("sessions", "home", "skills"):
        assert by_name[name].readonly and by_name[name].readonly_reason == "managed"
    for name in ("data", "tmp", "project"):
        assert not by_name[name].readonly and by_name[name].readonly_reason is None

    nested = browser(workspace).list("/project")
    assert nested.entries[0].path == "/project/plan.txt" and not nested.entries[0].readonly
    assert nested.parent == "/"


def test_project_instruction_files_are_read_only_at_any_depth(workspace):
    (workspace / "project").mkdir()
    (workspace / "AGENTS.md").write_text("top", encoding="utf-8")
    (workspace / "project" / "AGENTS.override.md").write_text("nested", encoding="utf-8")

    top = browser(workspace).list("/")
    agents = next(entry for entry in top.entries if entry.name == "AGENTS.md")
    assert agents.readonly and agents.readonly_reason == "protected"
    nested = browser(workspace).list("/project")
    assert nested.entries[0].readonly and nested.entries[0].readonly_reason == "protected"

    with pytest.raises(SandboxError) as error:
        browser(workspace).save("/AGENTS.md", "changed", revision=agents.revision)
    assert error.value.code == "workspace_readonly"


def test_text_read_revision_save_conflict_and_delete(workspace):
    (workspace / "notes.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    subject = browser(workspace)
    listing = subject.list("/")
    entry = next(item for item in listing.entries if item.name == "notes.txt")

    first = subject.read("/notes.txt", max_lines=2)
    assert first.content == "one\ntwo" and first.total_lines == 3 and first.next_line == 3
    assert first.readonly is False and first.binary is False

    new_revision = subject.save("/notes.txt", "one\ntwo\nthree\nfour\n", revision=first.revision)
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "one\ntwo\nthree\nfour\n"
    with pytest.raises(SandboxError) as conflict:
        subject.save("/notes.txt", "stale", revision=first.revision)
    assert conflict.value.code == "workspace_file_conflict"

    re_read = subject.read("/notes.txt")
    assert re_read.revision == new_revision
    subject.delete("/notes.txt")
    assert not (workspace / "notes.txt").exists()
    with pytest.raises(SandboxError) as missing:
        subject.read("/notes.txt")
    assert missing.value.code == "sandbox_not_found"


def test_managed_directories_can_be_read_but_not_written_or_deleted(workspace):
    target = workspace / "sessions" / "s1" / "outputs"
    target.mkdir(parents=True)
    (target / "report.txt").write_text("result", encoding="utf-8")
    subject = browser(workspace)
    assert subject.read("/sessions/s1/outputs/report.txt").content == "result"
    with pytest.raises(SandboxError) as write:
        subject.save("/sessions/s1/outputs/report.txt", "x", revision=subject.read(
            "/sessions/s1/outputs/report.txt").revision)
    assert write.value.code == "workspace_readonly"
    with pytest.raises(SandboxError) as delete:
        subject.delete("/sessions/s1/outputs/report.txt")
    assert delete.value.code == "workspace_readonly"


def test_paths_cannot_escape_or_follow_links_outside(workspace, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    os.symlink(outside, workspace / "escape")
    (workspace / "inside.txt").write_text("inside", encoding="utf-8")
    subject = browser(workspace)

    for path in ("/../outside/secret.txt", "/inside.txt/../../outside/secret.txt", "/escape/secret.txt"):
        with pytest.raises(SandboxError):
            subject.read(path)
    with pytest.raises(SandboxError):
        subject.save("/../outside/new.txt", "x", revision="")
    listed = subject.list("/")
    escape = next(entry for entry in listed.entries if entry.name == "escape")
    assert escape.kind == "symlink" and escape.readonly and escape.readonly_reason == "symlink"


def test_binary_files_are_marked_and_sizes_are_bounded(workspace):
    (workspace / "image.bin").write_bytes(b"\x00\x01\x02")
    subject = browser(workspace)
    result = subject.read("/image.bin")
    assert result.binary and result.content == ""
    with pytest.raises(SandboxError) as too_large:
        browser(workspace, quota=2).save("/big.txt", "12345", revision="")
    assert too_large.value.code == "workspace_quota_exceeded"


def test_missing_root_lists_as_empty_and_missing_child_is_not_found(tmp_path):
    subject = browser(tmp_path / "absent")
    assert subject.list("/").entries == ()
    with pytest.raises(SandboxError) as error:
        subject.list("/project")
    assert error.value.code == "sandbox_not_found"


def test_directories_are_never_deleted(workspace):
    (workspace / "project").mkdir()
    with pytest.raises(SandboxError) as error:
        browser(workspace).delete("/project")
    assert error.value.code == "workspace_is_a_directory"
