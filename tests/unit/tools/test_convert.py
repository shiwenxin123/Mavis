"""``marvis_convert`` 处理器测试：只读转换、写入转换与写根边界。"""

import csv
import json
import shutil
from pathlib import Path

from marvis.contracts import INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.policy import Policy
from marvis.tools.convert import convert, convert_to_file

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SAMPLE_CSV = FIXTURES / "sample.csv"
SAMPLE_TXT = FIXTURES / "sample.txt"


def _policy(root, write_roots=None, *, write_disabled=False):
    policy = Policy.from_env(
        cwd=str(root),
        allowed_roots=(root,),
        write_roots=write_roots or (root,),
    )
    if write_disabled:
        policy.allow_write = False
    return policy


def _copy_csv(tmp_path):
    target = tmp_path / "sample.csv"
    shutil.copyfile(SAMPLE_CSV, target)
    return target


def _execute_with_token(args, policy):
    """先 dry-run 取令牌，再执行同一计划；返回 (执行结果, 预览结果)。"""
    preview = convert_to_file(args, policy)
    assert preview.ok is True, preview.error
    assert preview.meta["dry_run"] is True
    assert preview.meta["untrusted"] is True
    executed = convert_to_file(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    return executed, preview


def test_convert_csv_to_json_returns_items_without_writing(tmp_path):
    source = _copy_csv(tmp_path)
    r = convert({"action": "convert", "path": str(source), "format": "json"}, _policy(tmp_path))
    assert r.ok is True
    assert isinstance(r.data, dict) and set(r.data) == {"items", "count", "truncated"}
    assert r.data["count"] == 4 and r.data["truncated"] is False
    assert r.data["items"][0]["month"] == "2026-01"
    assert r.meta["untrusted"] is True
    assert {path.name for path in tmp_path.iterdir()} == {"sample.csv"}


def test_convert_defaults_to_json(tmp_path):
    source = _copy_csv(tmp_path)
    r = convert({"action": "convert", "path": str(source)}, _policy(tmp_path))
    assert r.ok is True
    assert r.data["count"] == 4


def test_convert_rejects_unknown_format():
    r = convert(
        {"action": "convert", "path": str(SAMPLE_CSV), "format": "xml"}, _policy(FIXTURES)
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_convert_missing_file_is_not_found():
    r = convert(
        {"action": "convert", "path": str(FIXTURES / "missing.csv")}, _policy(FIXTURES)
    )
    assert r.ok is False and r.error.code == NOT_FOUND


def test_convert_outside_root_is_policy_denied():
    r = convert(
        {"action": "convert", "path": str(FIXTURES.parent / "conftest.py")}, _policy(FIXTURES)
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_convert_to_file_preview_then_execute_writes_json(tmp_path):
    source = _copy_csv(tmp_path)
    output = tmp_path / "out.json"
    args = {
        "action": "convert_to_file",
        "path": str(source),
        "format": "json",
        "output_path": str(output),
    }
    preview = convert_to_file(args, _policy(tmp_path))
    assert preview.ok is True and preview.meta["dry_run"] is True
    assert preview.meta["untrusted"] is True
    assert preview.data == {
        "path": str(source.resolve()),
        "output_path": str(output.resolve()),
        "format": "json",
        "overwrite": False,
    }
    assert not output.exists()

    r, _ = _execute_with_token(args, _policy(tmp_path))
    assert r.ok is True
    assert Path(r.data["output_path"]) == output.resolve()
    assert r.data["format"] == "json"
    assert r.data["bytes"] == output.stat().st_size > 0
    assert len(json.loads(output.read_text(encoding="utf-8"))) == 4


def test_convert_to_file_writes_csv(tmp_path):
    source = _copy_csv(tmp_path)
    output = tmp_path / "out.csv"
    r, _ = _execute_with_token(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "csv",
            "output_path": str(output),
        },
        _policy(tmp_path),
    )
    assert r.ok is True and output.is_file()
    with output.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4 and rows[0]["month"] == "2026-01"


def test_convert_to_file_writes_text(tmp_path):
    output = tmp_path / "out.txt"
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(FIXTURES, tmp_path),
        write_roots=(tmp_path,),
    )
    r, _ = _execute_with_token(
        {
            "action": "convert_to_file",
            "path": str(SAMPLE_TXT),
            "format": "text",
            "output_path": str(output),
        },
        policy,
    )
    assert r.ok is True and "marvis" in output.read_text(encoding="utf-8")


def test_convert_to_file_replay_is_rejected(tmp_path):
    source = _copy_csv(tmp_path)
    args = {
        "action": "convert_to_file",
        "path": str(source),
        "format": "json",
        "output_path": str(tmp_path / "out.json"),
    }
    policy = _policy(tmp_path)
    executed, preview = _execute_with_token(args, policy)
    assert executed.ok is True
    replay = convert_to_file(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]}, policy
    )
    assert replay.ok is False and replay.error.code == POLICY_DENIED


def test_convert_to_file_tampered_output_path_is_rejected(tmp_path):
    source = _copy_csv(tmp_path)
    out_a = tmp_path / "a.json"
    out_b = tmp_path / "b.json"
    policy = _policy(tmp_path)
    preview = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(out_a),
        },
        policy,
    )
    tampered = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(out_b),
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert tampered.ok is False and tampered.error.code == POLICY_DENIED
    assert not out_b.exists()


def test_convert_to_file_outside_write_root_is_policy_denied(tmp_path):
    source = _copy_csv(tmp_path)
    write_root = tmp_path / "write"
    write_root.mkdir()
    r = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(tmp_path / "outside.json"),
        },
        _policy(tmp_path, write_roots=(write_root,)),
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_convert_to_file_write_disabled_is_policy_denied(tmp_path, monkeypatch):
    source = _copy_csv(tmp_path)
    r, _ = _execute_with_token(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(tmp_path / "out.json"),
        },
        _policy(tmp_path, write_disabled=True),
    )
    assert r.ok is False and r.error.code == POLICY_DENIED
    assert not (tmp_path / "out.json").exists()


def test_convert_to_file_requires_format_and_output_path(tmp_path):
    source = _copy_csv(tmp_path)
    missing_format = convert_to_file(
        {"action": "convert_to_file", "path": str(source), "output_path": str(tmp_path / "a.json")},
        _policy(tmp_path),
    )
    assert missing_format.ok is False and missing_format.error.code == INVALID_ARGUMENT
    assert "format" in (missing_format.error.message or "")

    missing_output = convert_to_file(
        {"action": "convert_to_file", "path": str(source), "format": "json"},
        _policy(tmp_path),
    )
    assert missing_output.ok is False and missing_output.error.code == INVALID_ARGUMENT
    assert "output_path" in (missing_output.error.message or "")


def test_convert_to_file_unsupported_payload_is_invalid(tmp_path):
    source = _copy_csv(tmp_path)
    r, _ = _execute_with_token(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "markdown",
            "output_path": str(tmp_path / "out.md"),
        },
        _policy(tmp_path),
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert not (tmp_path / "out.md").exists()
