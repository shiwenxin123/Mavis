"""``marvis_files`` 处理器测试：只读分析、dry-run 预览与一次性确认令牌。"""

import os
import subprocess
import sys

import pytest

from marvis.contracts import DEPENDENCY_MISSING, NOT_FOUND, POLICY_DENIED
from marvis.policy import Policy
from marvis.tools.files import (
    analyze,
    compress,
    duplicates,
    empty_dirs,
    encoding,
    merge_pdf,
    rename,
)


def _policy(root):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def _symlink_file(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a file symlink on this platform: {exc}")


def _make_directory_link(link, target):
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                check=True,
                capture_output=True,
            )
        else:
            link.symlink_to(target, target_is_directory=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"cannot create a directory link on this platform: {exc}")


def _rename_args(root, **overrides):
    args = {"action": "rename", "root": str(root), "pattern": "lowercase"}
    args.update(overrides)
    return args


def test_dry_run_does_not_rename(tmp_path):
    f = tmp_path / "A.TXT"
    f.write_text("x", encoding="utf-8")
    r = rename(_rename_args(tmp_path), _policy(tmp_path))
    assert r.ok and r.meta["dry_run"] is True
    assert r.meta["untrusted"] is True
    assert r.data["items"][0]["new_name"] == "a.txt"
    assert r.data["count"] == 1
    assert r.data["truncated"] is False
    assert (tmp_path / "A.TXT").exists()


def test_execute_requires_token(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    r = rename(_rename_args(tmp_path, dry_run=False), _policy(tmp_path))
    assert r.ok is False and r.error.code == POLICY_DENIED
    assert r.error.hint


def test_non_ascii_token_is_policy_denied_not_internal(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    r = rename(
        _rename_args(tmp_path, dry_run=False, confirm_token="v1.令牌.令牌.令牌"),
        _policy(tmp_path),
    )
    assert r.ok is False and r.error.code == POLICY_DENIED
    assert r.error.hint


def test_execute_with_token_renames(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    p = _policy(tmp_path)
    preview = rename(_rename_args(tmp_path), p)
    r = rename(
        _rename_args(tmp_path, dry_run=False, confirm_token=preview.meta["confirm_token"]),
        p,
    )
    assert r.ok is True
    assert r.meta["dry_run"] is False
    assert r.data["items"][0]["status"] == "success"
    assert r.data["count"] == 1
    assert r.data["truncated"] is False
    assert (tmp_path / "a.txt").exists()


def test_preview_twice_yields_distinct_tokens_and_first_is_single_use(tmp_path):
    (tmp_path / "B.TXT").write_text("x", encoding="utf-8")
    p = _policy(tmp_path)
    first = rename(_rename_args(tmp_path), p)
    second = rename(_rename_args(tmp_path), p)
    assert first.ok and second.ok
    assert first.meta["confirm_token"] != second.meta["confirm_token"]

    token = first.meta["confirm_token"]
    executed = rename(_rename_args(tmp_path, dry_run=False, confirm_token=token), p)
    assert executed.ok is True
    assert (tmp_path / "b.txt").exists()

    replay = rename(_rename_args(tmp_path, dry_run=False, confirm_token=token), p)
    assert replay.ok is False and replay.error.code == POLICY_DENIED


def test_token_for_other_root_is_rejected(tmp_path):
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "A.TXT").write_text("x", encoding="utf-8")
    (root_b / "A.TXT").write_text("x", encoding="utf-8")
    p = _policy(tmp_path)
    preview = rename(_rename_args(root_a), p)
    r = rename(
        _rename_args(root_b, dry_run=False, confirm_token=preview.meta["confirm_token"]),
        p,
    )
    assert r.ok is False and r.error.code == POLICY_DENIED
    assert (root_b / "A.TXT").exists()


def test_duplicates_returns_items_and_untrusted(tmp_path):
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("same", encoding="utf-8")
    r = duplicates({"action": "duplicates", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True
    assert r.data["count"] == 1
    assert len(r.data["items"][0]["files"]) == 2
    assert r.meta["untrusted"] is True


def test_empty_dirs_returns_string_items(tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x.txt").write_text("x", encoding="utf-8")
    r = empty_dirs({"action": "empty_dirs", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True
    assert r.data["count"] == 1
    assert r.data["items"][0].endswith("empty")
    assert r.meta["untrusted"] is True


def test_empty_dirs_skips_junction_outside_root(tmp_path):
    outside = tmp_path / "outside"
    (outside / "inner_empty").mkdir(parents=True)
    root = tmp_path / "root"
    root.mkdir()
    _make_directory_link(root / "junction", outside)

    r = empty_dirs({"action": "empty_dirs", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert r.data["count"] == 0
    assert r.meta["skipped_outside_links"] >= 1


def test_analyze_returns_summary_as_untrusted(tmp_path):
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")
    r = analyze({"action": "analyze", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True
    assert r.data["file_count"] == 1
    assert r.meta["untrusted"] is True


def test_merge_pdf_without_inputs_returns_not_found(tmp_path):
    r = merge_pdf(
        {
            "action": "merge_pdf",
            "root": str(tmp_path),
            "output_path": str(tmp_path / "out.pdf"),
        },
        _policy(tmp_path),
    )
    assert r.ok is False and r.error.code == NOT_FOUND


def test_compress_previews_or_reports_dependency(tmp_path):
    r = compress({"action": "compress", "root": str(tmp_path)}, _policy(tmp_path))
    if r.ok:
        assert r.meta["dry_run"] is True and r.meta["confirm_token"]
        assert r.meta["untrusted"] is True
        assert r.data["items"] == []
        assert r.data["count"] == 0
        assert r.data["truncated"] is False
    else:
        assert r.error.code == DEPENDENCY_MISSING


def test_encoding_previews_or_reports_dependency(tmp_path):
    (tmp_path / "note.md").write_text("hi", encoding="utf-8")
    r = encoding({"action": "encoding", "root": str(tmp_path)}, _policy(tmp_path))
    if r.ok:
        assert r.meta["dry_run"] is True and r.meta["confirm_token"]
        assert r.meta["untrusted"] is True
        assert r.data["items"][0]["name"] == "note.md"
        assert r.data["count"] == 1
        assert r.data["truncated"] is False
    else:
        assert r.error.code == DEPENDENCY_MISSING


def test_analyze_excludes_symlink_outside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "inside.txt").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    _symlink_file(root / "link.txt", outside)

    r = analyze({"action": "analyze", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert r.data["file_count"] == 1
    assert r.meta["skipped_outside_links"] >= 1


def test_duplicates_does_not_hash_symlink_outside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("same", encoding="utf-8")
    outside = tmp_path / "b.txt"
    outside.write_text("same", encoding="utf-8")
    _symlink_file(root / "link.txt", outside)

    r = duplicates({"action": "duplicates", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert r.data["count"] == 0
    assert r.meta["skipped_outside_links"] >= 1


def test_rename_preview_skips_symlink_outside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "A.TXT").write_text("x", encoding="utf-8")
    outside = tmp_path / "B.TXT"
    outside.write_text("x", encoding="utf-8")
    _symlink_file(root / "B.TXT", outside)

    r = rename(_rename_args(root), _policy(root))
    assert r.ok is True
    assert [item["original"] for item in r.data["items"]] == ["A.TXT"]
    assert outside.exists()
    assert r.meta["skipped_outside_links"] >= 1


def test_compress_preview_skips_symlink_outside_root(tmp_path):
    image = pytest.importorskip("PIL.Image")
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.png"
    image.new("RGB", (8, 8), color=(1, 2, 3)).save(outside)
    _symlink_file(root / "link.png", outside)

    r = compress({"action": "compress", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert r.data["items"] == []
    assert r.meta["skipped_outside_links"] >= 1
    assert outside.is_file()


def test_compress_execute_with_token_shrinks_image(tmp_path):
    image = pytest.importorskip("PIL.Image")
    root = tmp_path / "root"
    root.mkdir()
    target = root / "photo.jpg"
    noisy = image.effect_noise((200, 200), 64).convert("RGB")
    noisy.save(target, quality=95)
    size_before = target.stat().st_size

    args = {"action": "compress", "root": str(root), "quality": 10}
    policy = _policy(root)
    preview = compress(args, policy)
    assert preview.ok is True and preview.meta["dry_run"] is True
    assert preview.meta["untrusted"] is True
    assert target.stat().st_size == size_before

    executed = compress(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert target.stat().st_size < size_before

    replay = compress(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert replay.ok is False and replay.error.code == POLICY_DENIED


def test_merge_pdf_preview_marks_untrusted(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    r = merge_pdf(
        {
            "action": "merge_pdf",
            "root": str(tmp_path),
            "output_path": str(tmp_path / "out.pdf"),
        },
        _policy(tmp_path),
    )
    assert r.ok is True and r.meta["dry_run"] is True
    assert r.meta["untrusted"] is True
    assert r.data["inputs"] == [str((tmp_path / "a.pdf").resolve())]


def test_merge_pdf_execute_with_token(tmp_path):
    pytest.importorskip("pikepdf")
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter

    for name in ("a.pdf", "b.pdf"):
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        with (tmp_path / name).open("wb") as handle:
            writer.write(handle)

    output = tmp_path / "merged.pdf"
    args = {
        "action": "merge_pdf",
        "root": str(tmp_path),
        "output_path": str(output),
    }
    policy = _policy(tmp_path)
    preview = merge_pdf(args, policy)
    assert preview.ok is True and not output.exists()

    executed = merge_pdf(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert executed.ok is True
    assert output.is_file() and executed.data["merged_count"] == 2

    replay = merge_pdf(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert replay.ok is False and replay.error.code == POLICY_DENIED


def test_encoding_execute_with_token(tmp_path):
    pytest.importorskip("chardet")
    root = tmp_path / "root"
    root.mkdir()
    text = "这是用于编码检测的中文文本，重复一些内容以便 chardet 正确识别编码。" * 4
    target = root / "note.txt"
    target.write_bytes(text.encode("gbk"))

    args = {"action": "encoding", "root": str(root), "target_encoding": "utf-8"}
    policy = _policy(root)
    preview = encoding(args, policy)
    assert preview.ok is True and preview.meta["dry_run"] is True
    assert target.read_bytes() == text.encode("gbk")

    executed = encoding(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert executed.ok is True
    assert target.read_text(encoding="utf-8") == text

    replay = encoding(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert replay.ok is False and replay.error.code == POLICY_DENIED
