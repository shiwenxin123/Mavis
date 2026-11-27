"""``marvis_files`` 处理器测试：只读分析、dry-run 预览与一次性确认令牌。"""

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


def _rename_args(root, **overrides):
    args = {"action": "rename", "root": str(root), "pattern": "lowercase"}
    args.update(overrides)
    return args


def test_dry_run_does_not_rename(tmp_path):
    f = tmp_path / "A.TXT"
    f.write_text("x", encoding="utf-8")
    r = rename(_rename_args(tmp_path), _policy(tmp_path))
    assert r.ok and r.meta["dry_run"] is True
    assert r.data["items"][0]["new_name"] == "a.txt"
    assert r.data["count"] == 1
    assert r.data["truncated"] is False
    assert (tmp_path / "A.TXT").exists()


def test_execute_requires_token(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    r = rename(_rename_args(tmp_path, dry_run=False), _policy(tmp_path))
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
        assert r.data["items"][0]["name"] == "note.md"
        assert r.data["count"] == 1
        assert r.data["truncated"] is False
    else:
        assert r.error.code == DEPENDENCY_MISSING
