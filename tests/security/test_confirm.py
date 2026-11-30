"""确认令牌安全回归：重放、篡改计划、过期与跨 action 复用全部被拒绝。

用例走 ``marvis_workflow`` 的真实 dry-run/执行分支（存储在工作流目录里的 ``notify``
步骤，不执行任何命令），令牌行为与处理器完全一致。
"""

import time

import marvis.policy as policy_module
from marvis.contracts import POLICY_DENIED
from marvis.core import workflow as workflow_core
from marvis.policy import TOKEN_TTL_SECONDS, Policy
from marvis.tools import get_registry


def _policy(monkeypatch, tmp_path) -> Policy:
    monkeypatch.setattr(workflow_core, "_workflow_dir", lambda: str(tmp_path / "workflows"))
    return Policy(
        cwd=tmp_path,
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
        allow_write=True,
        allow_exec=True,
        allow_network=False,
    )


def _create_workflow(name: str) -> None:
    workflow_core.create_workflow(
        name, [{"type": "notify", "name": "notify", "message": "done"}]
    )


def _preview(registry, policy: Policy, name: str = "benign") -> str:
    result = registry.call(
        "marvis_workflow", {"action": "workflow_run", "name": name}, policy
    )
    assert result.ok is True
    assert result.meta["dry_run"] is True
    assert result.meta["confirm_token"]
    return result.meta["confirm_token"]


def _execute(registry, policy: Policy, token: str, name: str = "benign"):
    return registry.call(
        "marvis_workflow",
        {
            "action": "workflow_run",
            "name": name,
            "dry_run": False,
            "confirm_token": token,
        },
        policy,
    )


def _spy_run_workflow(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_run(name, params=None):
        calls.append(name)
        return {"workflow": name, "results": []}

    monkeypatch.setattr(workflow_core, "run_workflow", fake_run)
    return calls


def test_confirm_token_cannot_be_replayed(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    _create_workflow("benign")
    calls = _spy_run_workflow(monkeypatch)
    registry = get_registry()
    token = _preview(registry, policy)

    first = _execute(registry, policy, token)
    assert first.ok is True
    assert first.meta["dry_run"] is False
    assert calls == ["benign"]

    second = _execute(registry, policy, token)
    assert second.ok is False
    assert second.error.code == POLICY_DENIED
    assert calls == ["benign"]


def test_confirm_token_is_bound_to_plan(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    _create_workflow("benign")
    _create_workflow("other")
    calls = _spy_run_workflow(monkeypatch)
    registry = get_registry()
    token = _preview(registry, policy, "benign")

    result = _execute(registry, policy, token, name="other")

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_confirm_token_expires_after_ttl(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    _create_workflow("benign")
    calls = _spy_run_workflow(monkeypatch)
    registry = get_registry()
    token = _preview(registry, policy)

    real_time = time.time
    monkeypatch.setattr(
        policy_module.time, "time", lambda: real_time() + TOKEN_TTL_SECONDS + 1
    )

    result = _execute(registry, policy, token)

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_confirm_token_minted_for_another_action_is_rejected(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    _create_workflow("benign")
    calls = _spy_run_workflow(monkeypatch)
    registry = get_registry()
    plan = {"action": "workflow_run", "name": "benign"}
    # 同一计划、不同 action_id 签发的令牌，在执行分支必须因签名不匹配被拒绝。
    token = policy.make_confirm_token("task_run", plan)

    result = _execute(registry, policy, token)

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_confirm_token_empty_or_garbage_is_rejected(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    _create_workflow("benign")
    calls = _spy_run_workflow(monkeypatch)
    registry = get_registry()

    for token in ("", "garbage", "v1.1.2"):
        result = _execute(registry, policy, token)
        assert result.ok is False
        assert result.error.code == POLICY_DENIED

    assert calls == []
