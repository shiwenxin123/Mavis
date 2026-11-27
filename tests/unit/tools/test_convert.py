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


def _policy(root, write_roots=None):
    return Policy.from_env(
        cwd=str(root),
        allowed_roots=(root,),
        write_roots=write_roots or (root,),
    )


def _copy_csv(tmp_path):
    target = tmp_path / "sample.csv"
    shutil.copyfile(SAMPLE_CSV, target)
    return target


def test_convert_csv_to_json_returns_data_without_writing(tmp_path):
    source = _copy_csv(tmp_path)
    r = convert({"action": "convert", "path": str(source), "format": "json"}, _policy(tmp_path))
    assert r.ok is True
    assert isinstance(r.data, list) and len(r.data) == 4
    assert r.data[0]["month"] == "2026-01"
    assert r.meta["untrusted"] is True
    assert {path.name for path in tmp_path.iterdir()} == {"sample.csv"}


def test_convert_defaults_to_json(tmp_path):
    source = _copy_csv(tmp_path)
    r = convert({"action": "convert", "path": str(source)}, _policy(tmp_path))
    assert r.ok is True
    assert isinstance(r.data, list)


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


def test_convert_to_file_writes_json_inside_write_root(tmp_path):
    source = _copy_csv(tmp_path)
    output = tmp_path / "out.json"
    r = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(output),
        },
        _policy(tmp_path),
    )
    assert r.ok is True
    assert Path(r.data["output_path"]) == output.resolve()
    assert r.data["format"] == "json"
    assert r.data["bytes"] == output.stat().st_size > 0
    assert len(json.loads(output.read_text(encoding="utf-8"))) == 4


def test_convert_to_file_writes_csv(tmp_path):
    source = _copy_csv(tmp_path)
    output = tmp_path / "out.csv"
    r = convert_to_file(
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
    r = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(SAMPLE_TXT),
            "format": "text",
            "output_path": str(output),
        },
        policy,
    )
    assert r.ok is True and "marvis" in output.read_text(encoding="utf-8")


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
    monkeypatch.setenv("MARVIS_ALLOW_WRITE", "0")
    r = convert_to_file(
        {
            "action": "convert_to_file",
            "path": str(source),
            "format": "json",
            "output_path": str(tmp_path / "out.json"),
        },
        _policy(tmp_path),
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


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
    r = convert_to_file(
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
