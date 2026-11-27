"""
Marvis — 通用 AI 智能助手核心库。

灵感源自腾讯 Marvis 马维斯，提供文件搜索、文档分析、系统管理、
安全巡检、工作流引擎等核心能力。可作为 Python 库导入、CLI 调用
或通过 MCP Server 向任何 AI 平台暴露。
"""

from marvis.version import __version__ as __version__
__all__ = [
    # core
    "search",
    "doc_analyzer",
    "file_organizer",
    "knowledge_base",
    "system_manager",
    "ocr",
    "format_converter",
    "task_scheduler",
    "web_monitor",
    "project_scanner",
    "security_audit",
    "batch_processor",
    "workflow",
]
