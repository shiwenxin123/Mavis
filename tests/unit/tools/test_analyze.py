"""``marvis_analyze`` 处理器测试：合同审查、数据分析、图表生成与文案润色。"""

from pathlib import Path

import pytest

from marvis.contracts import (
    DEPENDENCY_MISSING,
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    POLICY_DENIED,
)
from marvis.core import doc_analyzer
from marvis.policy import Policy
from marvis.tools import analyze
from marvis.tools.common import map_core_error

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SAMPLE_TXT = FIXTURES / "sample.txt"
SAMPLE_CSV = FIXTURES / "sample.csv"


def _policy(root=FIXTURES, write_roots=None):
    return Policy.from_env(
        cwd=str(root),
        allowed_roots=(root,),
        write_roots=write_roots or (root,),
    )


def _available(name):
    try:
        __import__(name)
    except ImportError:
        return False
    return True


def test_polish_returns_suggestions_and_untrusted():
    r = analyze.analyze_polish(
        {"action": "analyze_polish", "path": str(SAMPLE_TXT)}, _policy()
    )
    assert r.ok is True
    assert set(r.data) >= {"text_length", "suggestions", "score"}
    assert r.data["text_length"] > 0
    assert r.meta["untrusted"] is True


def test_contract_returns_review_sections():
    r = analyze.analyze_contract(
        {"action": "analyze_contract", "path": str(SAMPLE_TXT)}, _policy()
    )
    assert r.ok is True
    assert set(r.data) >= {"extracted", "risks", "checklist"}
    assert r.meta["untrusted"] is True


def test_missing_file_is_not_found():
    r = analyze.analyze_contract(
        {"action": "analyze_contract", "path": str(FIXTURES / "missing.txt")}, _policy()
    )
    assert r.ok is False and r.error.code == NOT_FOUND


def test_outside_root_is_policy_denied():
    outside = FIXTURES.parent / "conftest.py"
    r = analyze.analyze_polish(
        {"action": "analyze_polish", "path": str(outside)}, _policy()
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_missing_path_is_invalid():
    r = analyze.analyze_contract({"action": "analyze_contract"}, _policy())
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "path" in (r.error.message or "")


def test_read_missing_dependency(tmp_path, monkeypatch):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    def fake(path):
        doc_analyzer._MISSING["pdfplumber"] = "python -m pip install pdfplumber"
        return None

    monkeypatch.setattr(doc_analyzer, "read_file", fake)
    monkeypatch.setattr(doc_analyzer, "_MISSING", {})
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    r = analyze.analyze_contract({"action": "analyze_contract", "path": str(pdf)}, policy)
    assert r.ok is False and r.error.code == DEPENDENCY_MISSING
    assert "pip install pdfplumber" in (r.error.hint or "")


def test_data_returns_core_result(monkeypatch):
    expected = {"shape": [4, 3], "columns": ["month", "revenue", "orders"]}
    monkeypatch.setattr(doc_analyzer, "data_analysis", lambda path: expected)
    r = analyze.analyze_data(
        {"action": "analyze_data", "path": str(SAMPLE_CSV)}, _policy()
    )
    assert r.ok is True and r.data == expected
    assert r.meta["untrusted"] is True


def test_data_core_error_is_mapped(monkeypatch):
    monkeypatch.setattr(doc_analyzer, "data_analysis", lambda path: {"error": "仅支持 Excel/CSV 文件"})
    r = analyze.analyze_data(
        {"action": "analyze_data", "path": str(SAMPLE_TXT)}, _policy()
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


@pytest.mark.skipif(
    _available("pandas") and _available("matplotlib"),
    reason="绘图依赖已安装，无法断言缺少依赖的分支",
)
def test_chart_without_matplotlib_is_dependency_missing(tmp_path):
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(FIXTURES, tmp_path),
        write_roots=(tmp_path,),
    )
    args = {
        "action": "analyze_chart",
        "path": str(SAMPLE_CSV),
        "chart_type": "line",
        "output_path": str(tmp_path / "chart.png"),
    }
    preview = analyze.analyze_chart(args, policy)
    assert preview.ok is True and preview.meta["dry_run"] is True
    executed = analyze.analyze_chart(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert executed.ok is False and executed.error.code == DEPENDENCY_MISSING
    assert "matplotlib" in (executed.error.message or "")


def test_chart_preview_does_not_call_core(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(doc_analyzer, "generate_chart", lambda *a, **k: called.append(True))
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(FIXTURES, tmp_path),
        write_roots=(tmp_path,),
    )
    out = tmp_path / "chart.png"
    r = analyze.analyze_chart(
        {"action": "analyze_chart", "path": str(SAMPLE_CSV), "output_path": str(out)},
        policy,
    )
    assert r.ok is True and called == []
    assert r.meta["dry_run"] is True and r.meta["untrusted"] is True
    assert r.meta["confirm_token"]
    assert r.data == {
        "input_path": str(SAMPLE_CSV.resolve()),
        "output_path": str(out.resolve()),
        "chart_type": "auto",
        "columns": [],
        "overwrite": False,
    }
    assert not out.exists()


def test_chart_execute_with_token_writes(tmp_path, monkeypatch):
    def fake_chart(filepath, chart_type="auto", output_path=None, columns=None):
        Path(output_path).write_bytes(b"PNG")
        return {"chart_path": output_path, "chart_type": chart_type}

    monkeypatch.setattr(doc_analyzer, "generate_chart", fake_chart)
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(FIXTURES, tmp_path),
        write_roots=(tmp_path,),
    )
    out = tmp_path / "chart.png"
    args = {
        "action": "analyze_chart",
        "path": str(SAMPLE_CSV),
        "chart_type": "bar",
        "output_path": str(out),
        "columns": ["revenue"],
    }
    preview = analyze.analyze_chart(args, policy)
    assert not out.exists()

    executed = analyze.analyze_chart(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False and executed.meta["untrusted"] is True
    assert executed.data == {"chart_path": str(out.resolve()), "chart_type": "bar"}
    assert out.read_bytes() == b"PNG"

    replay = analyze.analyze_chart(
        {**args, "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
    )
    assert replay.ok is False and replay.error.code == POLICY_DENIED


def test_chart_tampered_output_path_is_policy_denied(tmp_path, monkeypatch):
    monkeypatch.setattr(
        doc_analyzer,
        "generate_chart",
        lambda filepath, chart_type="auto", output_path=None, columns=None: {
            "chart_path": output_path,
            "chart_type": chart_type,
        },
    )
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(FIXTURES, tmp_path),
        write_roots=(tmp_path,),
    )
    out_a = tmp_path / "a.png"
    out_b = tmp_path / "b.png"
    preview = analyze.analyze_chart(
        {"action": "analyze_chart", "path": str(SAMPLE_CSV), "output_path": str(out_a)},
        policy,
    )
    tampered = analyze.analyze_chart(
        {
            "action": "analyze_chart",
            "path": str(SAMPLE_CSV),
            "output_path": str(out_b),
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert tampered.ok is False and tampered.error.code == POLICY_DENIED
    assert not out_b.exists()


def test_chart_requires_output_path():
    r = analyze.analyze_chart(
        {"action": "analyze_chart", "path": str(SAMPLE_CSV)}, _policy()
    )
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "output_path" in (r.error.message or "")


def test_chart_output_outside_write_root_is_policy_denied():
    r = analyze.analyze_chart(
        {
            "action": "analyze_chart",
            "path": str(SAMPLE_CSV),
            "output_path": str(FIXTURES.parent / "chart.png"),
        },
        _policy(),
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_map_core_error_dependency_branch_includes_install_hint():
    r = map_core_error({"error": "需要 pandas；运行 pip install pandas"}, action="x")
    assert r.ok is False and r.error.code == DEPENDENCY_MISSING
    assert "pip install pandas" in (r.error.hint or "")


def test_map_core_error_unsupported_branch_is_invalid_argument():
    r = map_core_error({"error": "仅支持 Excel/CSV 文件"}, action="x")
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_map_core_error_other_branch_is_internal():
    r = map_core_error({"error": "处理失败"}, action="x")
    assert r.ok is False and r.error.code == INTERNAL
