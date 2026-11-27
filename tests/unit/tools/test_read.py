"""``marvis_read`` 处理器测试：内容、截断、未信任标记与错误映射。"""

from pathlib import Path

from marvis.contracts import DEPENDENCY_MISSING, INTERNAL, INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.core import doc_analyzer
from marvis.policy import Policy
from marvis.tools.read import read

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SAMPLE = FIXTURES / "sample.txt"


def _policy(root=FIXTURES):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def test_read_returns_content_truncated_and_untrusted():
    r = read({"action": "file", "path": str(SAMPLE)}, _policy())
    assert r.ok is True
    assert "marvis" in r.data["content"]
    assert r.data["truncated"] is False
    assert r.data["path"] == str(SAMPLE.resolve())
    assert r.meta["untrusted"] is True


def test_read_truncates_to_max_chars():
    r = read({"action": "file", "path": str(SAMPLE), "max_chars": 10}, _policy())
    assert r.ok is True
    assert len(r.data["content"]) == 10
    assert r.data["truncated"] is True


def test_read_missing_file_is_not_found():
    r = read({"action": "file", "path": str(FIXTURES / "missing.txt")}, _policy())
    assert r.ok is False and r.error.code == NOT_FOUND


def test_read_outside_root_is_policy_denied():
    outside = FIXTURES.parent / "conftest.py"
    r = read({"action": "file", "path": str(outside)}, _policy())
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_read_missing_path_is_invalid():
    r = read({"action": "file"}, _policy())
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "path" in (r.error.message or "")


def test_read_missing_dependency_is_reported_on_every_call(tmp_path, monkeypatch):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    def fake(path):
        doc_analyzer._MISSING["pdfplumber"] = "python -m pip install pdfplumber"
        return None

    monkeypatch.setattr(doc_analyzer, "read_file", fake)
    monkeypatch.setattr(doc_analyzer, "_MISSING", {})
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    for _ in range(2):
        r = read({"action": "file", "path": str(pdf)}, policy)
        assert r.ok is False and r.error.code == DEPENDENCY_MISSING
        assert "pip install pdfplumber" in (r.error.hint or "")


def test_read_empty_file_with_stale_missing_is_internal(tmp_path, monkeypatch):
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        doc_analyzer,
        "_MISSING",
        {"pdfplumber": "python -m pip install pdfplumber"},
    )
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    r = read({"action": "file", "path": str(empty)}, policy)
    assert r.ok is False and r.error.code == INTERNAL
    assert "empty.txt" in (r.error.message or "")


def test_read_unreadable_content_is_internal(monkeypatch):
    monkeypatch.setattr(doc_analyzer, "read_file", lambda path: None)
    monkeypatch.setattr(doc_analyzer, "_MISSING", {})
    r = read({"action": "file", "path": str(SAMPLE)}, _policy())
    assert r.ok is False and r.error.code == INTERNAL


def test_read_unexpected_exception_is_internal(monkeypatch):
    def boom(path):
        raise RuntimeError("boom")

    monkeypatch.setattr(doc_analyzer, "read_file", boom)
    r = read({"action": "file", "path": str(SAMPLE)}, _policy())
    assert r.ok is False and r.error.code == INTERNAL
    assert "boom" in r.error.message
