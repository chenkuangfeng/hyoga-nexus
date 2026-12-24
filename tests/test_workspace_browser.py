"""Workspace browser: path safety, read-only rules, revisions, empty dir deletion and quotas."""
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


def test_listing_hides_runtime_noise_and_shows_business_dirs(workspace):
    for name in ("sessions", "home", "skills", "tmp", ".jobs", "__pycache__", "data", "projects", "uploads"):
        (workspace / name).mkdir()
    (workspace / "projects" / "plan.txt").write_text("plan", encoding="utf-8")
    (workspace / "home" / "cache.bin").write_bytes(b"x" * 1024)
    (workspace / ".jobs" / "j1").write_text("pid", encoding="utf-8")

    subject = browser(workspace)
    root = subject.list("/")
    by_name = {entry.name: entry for entry in root.entries}
    assert set(by_name) == {"data", "projects", "uploads"}
    for name in ("data", "projects", "uploads"):
        assert not by_name[name].readonly and by_name[name].readonly_reason is None
    # Quota counts only pure user workspace files, excluding legacy runtime or hidden noise.
    assert subject.usage()["used"] == 4

    nested = subject.list("/projects")
    assert nested.entries[0].path == "/projects/plan.txt" and not nested.entries[0].readonly
    assert nested.parent == "/"


def test_owner_can_edit_and_delete_agents_md_in_workspace_browser(workspace):
    (workspace / "projects").mkdir()
    (workspace / "AGENTS.md").write_text("top", encoding="utf-8")
    (workspace / "projects" / "AGENTS.override.md").write_text("nested", encoding="utf-8")

    subject = browser(workspace)
    top = subject.list("/")
    agents = next(entry for entry in top.entries if entry.name == "AGENTS.md")
    assert not agents.readonly and agents.readonly_reason is None
    nested = subject.list("/projects")
    assert not nested.entries[0].readonly and nested.entries[0].readonly_reason is None

    new_rev = subject.save("/AGENTS.md", "updated by owner", revision=agents.revision)
    assert new_rev != agents.revision
    assert (workspace / "AGENTS.md").read_text(encoding="utf-8") == "updated by owner"
    subject.delete("/AGENTS.md")
    assert not (workspace / "AGENTS.md").exists()


def test_text_read_revision_save_conflict_and_delete(workspace):
    (workspace / "notes.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    subject = browser(workspace)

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


def test_managed_directories_cannot_be_written_or_deleted(workspace):
    target = workspace / "sessions" / "s1" / "outputs"
    target.mkdir(parents=True)
    (target / "report.txt").write_text("result", encoding="utf-8")
    subject = browser(workspace)
    with pytest.raises(SandboxError) as listed:
        subject.list("/sessions")
    assert listed.value.code == "workspace_not_found"
    with pytest.raises(SandboxError) as write:
        subject.save("/sessions/s1/outputs/report.txt", "x", revision="")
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
        subject.list("/projects")
    assert error.value.code == "sandbox_not_found"


def test_empty_directory_can_be_deleted_and_non_empty_is_refused(workspace):
    empty = workspace / "empty_folder"
    empty.mkdir()
    non_empty = workspace / "projects"
    non_empty.mkdir()
    (non_empty / "main.py").write_text("print(1)\n", encoding="utf-8")

    subject = browser(workspace)
    subject.delete("/empty_folder")
    assert not empty.exists()

    with pytest.raises(SandboxError) as error:
        subject.delete("/projects")
    assert error.value.code == "workspace_directory_not_empty"
    assert non_empty.exists()
