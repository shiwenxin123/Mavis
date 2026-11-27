"""``marvis_search`` 处理器测试：策略边界、参数校验与核心错误映射。"""

from marvis.contracts import INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.policy import Policy
from marvis.tools.search import search


def _policy(root):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def test_search_by_name_returns_items(tmp_path):
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    policy = _policy(tmp_path)
    r = search(
        {"action": "search", "mode": "name", "keyword": "a.txt", "root": str(tmp_path)},
        policy,
    )
    assert r.ok is True
    assert r.data["count"] == 1 and r.data["items"][0]["name"] == "a.txt"
    assert r.meta["mode"] == "name"
    assert r.meta["untrusted"] is True


def test_search_content_mode_flags_untrusted(tmp_path):
    (tmp_path / "a.txt").write_text("hello marvis", encoding="utf-8")
    policy = _policy(tmp_path)
    r = search(
        {"action": "search", "mode": "content", "keyword": "marvis", "root": str(tmp_path)},
        policy,
    )
    assert r.ok is True
    assert r.data["count"] == 1
    assert r.data["items"][0]["match_text"] == "hello marvis"
    assert r.meta["untrusted"] is True


def test_search_rejects_outside_root(tmp_path):
    policy = _policy(tmp_path)
    r = search(
        {"action": "search", "mode": "name", "keyword": "x", "root": str(tmp_path / "..")},
        policy,
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_regex_mode_requires_pattern(tmp_path):
    policy = _policy(tmp_path)
    r = search({"action": "search", "mode": "regex", "root": str(tmp_path)}, policy)
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "pattern" in (r.error.hint or "")


def test_missing_root_is_invalid(tmp_path):
    policy = _policy(tmp_path)
    r = search({"action": "search", "mode": "name"}, policy)
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "root" in (r.error.message or "")


def test_empty_root_is_invalid(tmp_path):
    policy = _policy(tmp_path)
    r = search({"action": "search", "mode": "name", "root": "   "}, policy)
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_core_error_maps_to_not_found(tmp_path):
    policy = _policy(tmp_path)
    missing = tmp_path / "missing"
    r = search({"action": "search", "mode": "name", "root": str(missing)}, policy)
    assert r.ok is False and r.error.code == NOT_FOUND
    assert "missing" in r.error.message
