"""``marvis_help`` 处理器测试：能力清单摘要，且不泄露处理器路径。"""

import json

from marvis.policy import Policy
from marvis.tools.help import help


def _policy():
    return Policy.from_env()


def test_help_lists_groups_and_actions_without_handlers():
    r = help({}, _policy())
    assert r.ok is True
    groups = r.data["groups"]
    by_name = {group["mcp_name"]: group for group in groups}
    assert {"marvis_search", "marvis_read", "marvis_help"} <= set(by_name)

    search = by_name["marvis_search"]
    assert search["group"] == "search"
    action = search["actions"][0]
    assert set(action) == {"id", "title", "risk", "requires", "required_params"}
    assert action["id"] == "search"
    assert action["risk"] == "read"
    assert action["required_params"] == ["root"]

    read_action = by_name["marvis_read"]["actions"][0]
    assert read_action["required_params"] == ["path"]
    assert by_name["marvis_help"]["actions"][0]["required_params"] == []

    serialized = json.dumps(r.data, ensure_ascii=False)
    assert "handler" not in serialized
    assert "marvis.tools." not in serialized


def test_help_ignores_arguments():
    assert help({"anything": 1}, _policy()).ok is True
