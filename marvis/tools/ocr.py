"""``marvis_ocr`` 处理器：Tesseract 门控下的图片识别与目录文字检索。"""

from pathlib import Path

from marvis.contracts import (
    DEPENDENCY_MISSING,
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    ToolResult,
    err,
    items,
    ok,
)
from marvis.core import ocr
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error

TESSERACT_HINT = "winget install UB-Mannheim.TesseractOCR"
DEFAULT_LANG = "chi_sim+eng"
DEFAULT_MAX_FILES = 50


def _resolve_path(
    args: dict, policy: Policy, name: str, *, directory: bool = False
) -> tuple[Path | None, ToolResult | None]:
    raw = args.get(name)
    if not isinstance(raw, str) or not raw.strip():
        label = "目录" if directory else "文件"
        return None, err(
            INVALID_ARGUMENT,
            f"缺少参数 {name}",
            hint=f"提供一个允许访问的{label}路径",
        )
    try:
        resolved = policy.resolve_path(raw)
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)
    exists = resolved.is_dir() if directory else resolved.is_file()
    if not exists:
        label = "目录" if directory else "文件"
        return None, err(
            NOT_FOUND,
            f"{label}不存在: {resolved}",
            hint=f"确认路径指向一个已存在的{label}",
        )
    return resolved, None


def _missing_tesseract() -> ToolResult:
    return err(DEPENDENCY_MISSING, "未安装 Tesseract OCR", hint=TESSERACT_HINT)


def _parse_lang(args: dict) -> tuple[str | None, ToolResult | None]:
    lang = args.get("lang", DEFAULT_LANG)
    if not isinstance(lang, str) or not lang.strip():
        return None, err(
            INVALID_ARGUMENT,
            "lang 必须是非空字符串",
            hint=f"例如 {DEFAULT_LANG}",
        )
    return lang, None


def ocr_image_action(args: dict, policy: Policy) -> ToolResult:
    path, failure = _resolve_path(args, policy, "path")
    if failure is not None:
        return failure
    lang, failure = _parse_lang(args)
    if failure is not None:
        return failure

    try:
        if not ocr.check_tesseract():
            return _missing_tesseract()
        text, error = ocr.ocr_image(str(path), lang)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    if error:
        return map_core_error({"error": error}, action="ocr_image")
    return ok({"text": text}, untrusted=True)


def ocr_search_action(args: dict, policy: Policy) -> ToolResult:
    root, failure = _resolve_path(args, policy, "root", directory=True)
    if failure is not None:
        return failure

    keyword = args.get("keyword")
    if not isinstance(keyword, str) or not keyword.strip():
        return err(INVALID_ARGUMENT, "缺少参数 keyword", hint="提供一个非空关键词")

    ext = args.get("ext", "")
    if not isinstance(ext, str):
        return err(INVALID_ARGUMENT, "ext 必须是字符串", hint="例如 .png，空表示全部图片")

    lang, failure = _parse_lang(args)
    if failure is not None:
        return failure

    try:
        max_files = int(args.get("max_files", DEFAULT_MAX_FILES))
    except (TypeError, ValueError):
        return err(
            INVALID_ARGUMENT,
            "max_files 必须是整数",
            hint=f"传入一个大于 0 的整数，默认 {DEFAULT_MAX_FILES}",
        )
    if max_files < 1:
        return err(INVALID_ARGUMENT, "max_files 必须大于 0", hint=f"默认 {DEFAULT_MAX_FILES}")

    try:
        if not ocr.check_tesseract():
            return _missing_tesseract()
        results = ocr.scan_and_ocr(str(root), ext or None, lang, max_files)
        matches = ocr.search_by_text(results, keyword)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    return items(
        matches,
        untrusted=True,
        skipped_outside_links=getattr(results, "skipped_outside_links", 0),
    )
