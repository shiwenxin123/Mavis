"""``marvis_knowledge`` 处理器：图库/文档库索引与关键词检索。"""

from pathlib import Path

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, items
from marvis.core import knowledge_base
from marvis.policy import Policy, PolicyError

_DEFAULT_LIMIT = 200


def _resolve_root(args: dict, policy: Policy) -> tuple[Path | None, ToolResult | None]:
    raw = args.get("root")
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            "缺少参数 root",
            hint="提供一个允许访问的知识库根目录",
        )
    try:
        resolved = policy.resolve_path(raw)
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)
    if not resolved.is_dir():
        return None, err(
            NOT_FOUND,
            f"目录不存在: {resolved}",
            hint="确认路径指向一个已存在的目录",
        )
    return resolved, None


def _resolve_limit(args: dict, name: str) -> tuple[int | None, ToolResult | None]:
    try:
        value = int(args.get(name, _DEFAULT_LIMIT))
    except (TypeError, ValueError):
        return None, err(
            INVALID_ARGUMENT,
            f"{name} 必须是整数",
            hint=f"传入一个大于 0 的整数，默认 {_DEFAULT_LIMIT}",
        )
    if value < 1:
        return None, err(
            INVALID_ARGUMENT,
            f"{name} 必须大于 0",
            hint=f"默认 {_DEFAULT_LIMIT}",
        )
    return value, None


def knowledge_gallery(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure
    max_images, failure = _resolve_limit(args, "max_images")
    if failure is not None:
        return failure

    try:
        gallery = knowledge_base.build_image_gallery(str(root), max_images)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(
        gallery,
        untrusted=True,
        skipped_outside_links=getattr(gallery, "skipped_outside_links", 0),
    )


def knowledge_library(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure
    max_files, failure = _resolve_limit(args, "max_files")
    if failure is not None:
        return failure

    try:
        library = knowledge_base.build_doc_library(str(root), max_files)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(
        library,
        untrusted=True,
        skipped_outside_links=getattr(library, "skipped_outside_links", 0),
    )


def knowledge_search(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    keyword = args.get("keyword")
    if not isinstance(keyword, str) or not keyword.strip():
        return err(INVALID_ARGUMENT, "缺少参数 keyword", hint="提供一个非空关键词")

    kind = args.get("kind", "images")
    if kind not in ("images", "documents"):
        return err(
            INVALID_ARGUMENT,
            f"不支持的 kind: {kind!r}",
            hint="可用类型: images、documents",
        )

    try:
        if kind == "images":
            index = knowledge_base.build_image_gallery(str(root), _DEFAULT_LIMIT)
            matches = knowledge_base.search_gallery(index, keyword=keyword)
        else:
            index = knowledge_base.build_doc_library(str(root), _DEFAULT_LIMIT)
            matches = knowledge_base.search_library(index, keyword=keyword)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(
        matches,
        untrusted=True,
        skipped_outside_links=getattr(index, "skipped_outside_links", 0),
    )
