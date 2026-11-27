"""``marvis_ocr`` 处理器测试：Tesseract 门控、单图识别与目录检索。"""

import os
from pathlib import Path

import pytest

from marvis.contracts import DEPENDENCY_MISSING, INTERNAL, INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.core import ocr as ocr_core
from marvis.policy import Policy
from marvis.tools.ocr import ocr_image_action, ocr_search_action

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SAMPLE_PNG = FIXTURES / "sample.png"


def _policy(root=FIXTURES):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def _symlink_file(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a file symlink on this platform: {exc}")


def test_image_without_tesseract_is_dependency_missing(monkeypatch):
    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: False)
    r = ocr_image_action({"action": "ocr_image", "path": str(SAMPLE_PNG)}, _policy())
    assert r.ok is False and r.error.code == DEPENDENCY_MISSING
    assert "UB-Mannheim" in (r.error.hint or "")


def test_search_without_tesseract_is_dependency_missing(monkeypatch):
    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: False)
    r = ocr_search_action(
        {"action": "ocr_search", "root": str(FIXTURES), "keyword": "hello"}, _policy()
    )
    assert r.ok is False and r.error.code == DEPENDENCY_MISSING


def test_image_returns_text_and_untrusted(monkeypatch):
    pytest.importorskip("pytesseract")
    pytest.importorskip("PIL")
    import pytesseract

    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: True)
    monkeypatch.setattr(pytesseract, "image_to_string", lambda img, lang=None: "  hello ocr  \n")
    r = ocr_image_action({"action": "ocr_image", "path": str(SAMPLE_PNG)}, _policy())
    assert r.ok is True
    assert r.data["text"] == "hello ocr"
    assert r.meta["untrusted"] is True


def test_search_matches_ocr_text(monkeypatch):
    pytest.importorskip("pytesseract")
    pytest.importorskip("PIL")
    import pytesseract

    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: True)
    monkeypatch.setattr(
        pytesseract, "image_to_string", lambda img, lang=None: "invoice\namount 1200\n"
    )
    r = ocr_search_action(
        {
            "action": "ocr_search",
            "root": str(FIXTURES),
            "keyword": "invoice",
            "ext": ".png",
        },
        _policy(),
    )
    assert r.ok is True
    assert r.data["count"] == 1
    item = r.data["items"][0]
    assert item["name"] == "sample.png"
    assert item["match_lines"] == ["invoice"]
    assert r.meta["untrusted"] is True


def test_image_ocr_failure_is_internal(monkeypatch):
    pytest.importorskip("pytesseract")
    pytest.importorskip("PIL")
    import pytesseract

    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: True)

    def boom(img, lang=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(pytesseract, "image_to_string", boom)
    r = ocr_image_action({"action": "ocr_image", "path": str(SAMPLE_PNG)}, _policy())
    assert r.ok is False and r.error.code == INTERNAL
    assert "boom" in (r.error.message or "")


def test_image_missing_file_is_not_found(monkeypatch):
    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: True)
    r = ocr_image_action(
        {"action": "ocr_image", "path": str(FIXTURES / "missing.png")}, _policy()
    )
    assert r.ok is False and r.error.code == NOT_FOUND


def test_image_missing_path_is_invalid():
    r = ocr_image_action({"action": "ocr_image"}, _policy())
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "path" in (r.error.message or "")


def test_search_requires_keyword():
    r = ocr_search_action({"action": "ocr_search", "root": str(FIXTURES)}, _policy())
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "keyword" in (r.error.message or "")


def test_outside_root_is_policy_denied():
    r = ocr_image_action(
        {"action": "ocr_image", "path": str(FIXTURES.parent / "conftest.py")}, _policy()
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_search_does_not_ocr_symlink_image_outside_root(monkeypatch, tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"not-an-image")
    root = tmp_path / "root"
    root.mkdir()
    _symlink_file(root / "link.png", outside)

    monkeypatch.setattr(ocr_core, "check_tesseract", lambda: True)
    calls = []

    def fake_ocr(path, lang=None):
        calls.append(path)
        return "invoice", None

    monkeypatch.setattr(ocr_core, "ocr_image", fake_ocr)
    r = ocr_search_action(
        {"action": "ocr_search", "root": str(root), "keyword": "invoice", "ext": ".png"},
        _policy(root),
    )
    assert r.ok is True
    assert calls == []
    assert r.data["count"] == 0
    assert r.meta["skipped_outside_links"] >= 1
