"""
跨平台文件系统工具。
"""

import os
import stat
from datetime import datetime
from typing import Iterator, Optional


class ScanList(list):
    """递归扫描结果列表，额外记录被跳过的越界链接数量。"""

    skipped_outside_links = 0


def _is_within_real(root_real: str, path_real: str) -> bool:
    """比较 realpath 后 ``path`` 是否位于 ``root`` 内（不同盘符视为越界）。"""
    try:
        common = os.path.normcase(os.path.commonpath([root_real, path_real]))
    except ValueError:
        return False
    return common == os.path.normcase(root_real)


class RootScan:
    """递归扫描的共享越界防护：任何解析后逃出 ``root`` 的条目一律跳过。

    与 ``security_audit._is_within_real`` 使用同一条规则：比较 ``os.path.realpath``。
    ``os.walk`` 默认不跟随符号链接目录，但 Windows junction 会被当作真实目录，
    因此在遍历入口先剪枝目录名，再对每个文件路径复核。被跳过的条目计入
    ``skipped_outside_links``，由处理器写入 ``meta``。
    """

    def __init__(self, root: str) -> None:
        self.root = os.path.realpath(root)
        self.skipped_outside_links = 0

    def contains(self, path: str) -> bool:
        inside = _is_within_real(self.root, os.path.realpath(path))
        if not inside:
            self.skipped_outside_links += 1
        return inside

    def prune(self, dirpath: str, dirnames: list[str], skip_dirs: set[str] | None = None) -> None:
        """原地移除应跳过的子目录名（黑名单目录与越界链接）。"""
        skip = skip_dirs or set()
        dirnames[:] = [
            name
            for name in dirnames
            if name not in skip and self.contains(os.path.join(dirpath, name))
        ]

    def files(self, dirpath: str, filenames: list[str]) -> Iterator[str]:
        """产出位于根内的文件绝对路径；越界链接被跳过并计数。"""
        for name in filenames:
            full = os.path.join(dirpath, name)
            if self.contains(full):
                yield full

    def finish(self, results: ScanList) -> ScanList:
        results.skipped_outside_links = self.skipped_outside_links
        return results


def format_size(size_bytes: int) -> str:
    """格式化文件大小为人类可读形式"""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def file_metadata(path: str) -> dict:
    """获取文件元数据"""
    try:
        st = os.stat(path)
        return {
            "path": os.path.abspath(path),
            "name": os.path.basename(path),
            "ext": os.path.splitext(path)[1].lower(),
            "size_bytes": st.st_size,
            "size_readable": format_size(st.st_size),
            "modified": datetime.fromtimestamp(st.st_mtime).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "created": datetime.fromtimestamp(st.st_ctime).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "is_dir": stat.S_ISDIR(st.st_mode),
            "is_link": os.path.islink(path),
        }
    except (PermissionError, OSError) as e:
        return {"path": os.path.abspath(path), "error": str(e)}


def find_files(
    root: str,
    pattern: Optional[str] = None,
    ext: Optional[str] = None,
    max_depth: Optional[int] = None,
    limit: int = 200,
    skip_dirs: Optional[set] = None,
) -> list:
    """通用文件查找器"""
    if skip_dirs is None:
        skip_dirs = {
            ".git", "node_modules", "__pycache__", ".venv", "venv",
            ".idea", ".vs", ".BIN", "System Volume Information",
        }

    results = ScanList()
    scan = RootScan(root)
    root_depth = len(os.path.normpath(root).split(os.sep))

    for dirpath, dirnames, filenames in os.walk(root):
        # 跳过黑名单目录与逃出根目录的链接
        scan.prune(dirpath, dirnames, skip_dirs)

        # 深度限制
        if max_depth is not None:
            current_depth = len(os.path.normpath(dirpath).split(os.sep)) - root_depth
            if current_depth >= max_depth:
                dirnames[:] = []

        for full in scan.files(dirpath, filenames):
            f = os.path.basename(full)
            # 扩展名过滤
            if ext and not f.lower().endswith(ext.lower()):
                continue
            # 模式过滤
            if pattern and pattern.lower() not in f.lower():
                continue

            results.append(full)
            if len(results) >= limit:
                return scan.finish(results)

    return scan.finish(results)


def safe_read(
    path: str,
    encoding: str = "utf-8",
    max_size_mb: int = 10,
) -> Optional[str]:
    """安全读取文本文件（带大小限制）"""
    try:
        size = os.path.getsize(path)
        if size > max_size_mb * 1024 * 1024 or size == 0:
            return None
        with open(path, "r", encoding=encoding, errors="ignore") as f:
            return f.read()
    except (PermissionError, OSError, UnicodeDecodeError):
        return None


def safe_read_lines(
    path: str,
    encoding: str = "utf-8",
    max_size_mb: int = 10,
) -> Optional[list]:
    """安全读取文本文件行（带大小限制）"""
    try:
        size = os.path.getsize(path)
        if size > max_size_mb * 1024 * 1024 or size == 0:
            return None
        with open(path, "r", encoding=encoding, errors="ignore") as f:
            return f.readlines()
    except (PermissionError, OSError, UnicodeDecodeError):
        return None
