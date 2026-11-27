"""``marvis_knowledge`` 处理器测试：图库、文档库与检索结果形状。"""

from pathlib import Path

from marvis.contracts import INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.policy import Policy
from marvis.tools import knowledge
from marvis.tools.knowledge import knowledge_gallery, knowledge_library, knowledge_search

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _policy(root):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def test_gallery_returns_items_for_fixtures():
    r = knowledge_gallery(
        {"action": "knowledge_gallery", "root": str(FIXTURES)}, _policy(FIXTURES)
    )
    assert r.ok is True
    assert r.data["count"] == len(r.data["items"])
    assert any(item["name"] == "sample.png" for item in r.data["items"])
    assert r.meta["untrusted"] is True


def test_library_returns_items_for_fixtures():
    r = knowledge_library(
        {"action": "knowledge_library", "root": str(FIXTURES)}, _policy(FIXTURES)
    )
    assert r.ok is True
    names = {item["name"] for item in r.data["items"]}
    assert {"sample.txt", "sample.csv"} <= names
    assert r.meta["untrusted"] is True


def test_empty_directory_is_empty_items_not_error(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    r = knowledge_gallery(
        {"action": "knowledge_gallery", "root": str(empty)}, _policy(empty)
    )
    assert r.ok is True
    assert r.data["count"] == 0 and r.data["items"] == []
    assert r.meta["untrusted"] is True


def test_search_images_by_keyword():
    r = knowledge_search(
        {"action": "knowledge_search", "root": str(FIXTURES), "keyword": "sample"},
        _policy(FIXTURES),
    )
    assert r.ok is True
    assert r.data["count"] == 1
    assert r.data["items"][0]["name"] == "sample.png"
    assert r.meta["untrusted"] is True


def test_search_documents_by_keyword():
    r = knowledge_search(
        {
            "action": "knowledge_search",
            "root": str(FIXTURES),
            "keyword": "sample",
            "kind": "documents",
        },
        _policy(FIXTURES),
    )
    assert r.ok is True
    names = {item["name"] for item in r.data["items"]}
    assert {"sample.txt", "sample.csv"} <= names


def test_search_requires_keyword():
    r = knowledge.knowledge_search(
        {"action": "knowledge_search", "root": str(FIXTURES)}, _policy(FIXTURES)
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "keyword" in (r.error.message or "")


def test_search_rejects_unknown_kind():
    r = knowledge.knowledge_search(
        {"action": "knowledge_search", "root": str(FIXTURES), "keyword": "x", "kind": "video"},
        _policy(FIXTURES),
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_missing_root_is_invalid():
    r = knowledge.knowledge_gallery({"action": "knowledge_gallery"}, _policy(FIXTURES))
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_non_directory_root_is_not_found(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("x", encoding="utf-8")
    r = knowledge_gallery(
        {"action": "knowledge_gallery", "root": str(target)}, _policy(tmp_path)
    )
    assert r.ok is False and r.error.code == NOT_FOUND


def test_outside_root_is_policy_denied():
    r = knowledge_gallery(
        {"action": "knowledge_gallery", "root": str(FIXTURES.parent)}, _policy(FIXTURES)
    )
    assert r.ok is False and r.error.code == POLICY_DENIED
