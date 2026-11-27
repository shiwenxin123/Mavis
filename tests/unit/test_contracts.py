from marvis.contracts import ToolError, err, items, ok


def test_ok_shape():
    r = ok({"x": 1}, count=1)
    assert r.ok is True and r.error is None
    assert r.to_dict() == {"ok": True, "data": {"x": 1}, "error": None, "meta": {"count": 1}}


def test_err_shape():
    r = err("INVALID_ARGUMENT", "bad root", hint="check root")
    d = r.to_dict()
    assert isinstance(r.error, ToolError)
    assert d["ok"] is False
    assert d["error"] == {
        "code": "INVALID_ARGUMENT", "message": "bad root",
        "hint": "check root", "retryable": False,
    }


def test_items_contract():
    r = items([1, 2], truncated=True, limit=2)
    assert r.data == {"items": [1, 2], "count": 2, "truncated": True}
    assert r.meta == {"limit": 2}
