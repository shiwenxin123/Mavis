"""
Marvis 定时任务与自动化 — 创建/管理/执行定时任务，支持 Windows 任务计划程序集成。

可导入使用：
    from marvis.core.task_scheduler import create_task, list_tasks, run_task, delete_task
"""

import json
import os
import re
import subprocess
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse

from marvis.utils.shell import run_powershell_env


TASK_DIR = os.path.join(os.path.expanduser("~"), ".marvis", "tasks")

_WEEKDAYS = {
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
}
_TIME_RE = re.compile(r"^(?:[01]?\d|2[0-3]):[0-5]\d$")
_EVERY_RE = re.compile(r"^(\d+)(min|h)$")
_TASK_NOT_FOUND_MARKERS = ("not found", "no msft_scheduledtask")


def _ensure_dir():
    os.makedirs(TASK_DIR, exist_ok=True)


def _task_file(name: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    return os.path.join(TASK_DIR, f"{safe}.json")


def _parse_schedule(schedule: str) -> str:
    """解析定时规则为 PowerShell 触发器。

    ``daily``/``weekly`` 的时间与星期 token 先做白名单校验，``every`` 的间隔必须是
    正整数加 ``min``/``h``；非法表达式抛 ``ValueError``，绝不进入脚本文本。
    """
    parts = schedule.lower().split(":")
    if parts[0] == "daily" and len(parts) >= 2:
        time_token = ":".join(parts[1:])
        if not _TIME_RE.fullmatch(time_token):
            raise ValueError(f"无效的每日执行时间: {time_token!r}（应为 HH:MM）")
        return f"New-ScheduledTaskTrigger -Daily -At '{time_token}'"
    elif parts[0] == "hourly":
        return "New-ScheduledTaskTrigger -Once -RepetitionInterval (New-TimeSpan -Hours 1)"
    elif parts[0] == "every" and len(parts) >= 2:
        interval = ":".join(parts[1:])
        match = _EVERY_RE.fullmatch(interval)
        if not match:
            raise ValueError(f"无效的间隔: {interval!r}（应为 Nmin 或 Nh）")
        amount = int(match.group(1))
        if amount <= 0:
            raise ValueError("间隔必须为正整数")
        unit = "Minutes" if match.group(2) == "min" else "Hours"
        return f"New-ScheduledTaskTrigger -Once -RepetitionInterval (New-TimeSpan -{unit} {amount})"
    elif parts[0] == "weekly" and len(parts) >= 3:
        weekday = parts[1]
        if weekday not in _WEEKDAYS:
            raise ValueError(f"无效的星期: {weekday!r}")
        time_token = ":".join(parts[2:])
        if not _TIME_RE.fullmatch(time_token):
            raise ValueError(f"无效的每周执行时间: {time_token!r}（应为 HH:MM）")
        return (
            f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {weekday.capitalize()}"
            f" -At '{time_token}'"
        )
    return "New-ScheduledTaskTrigger -Daily -At '09:00'"


def create_task(
    name: str,
    task_type: str,
    command: Optional[str] = None,
    url: Optional[str] = None,
    schedule: Optional[str] = None,
    keyword: Optional[str] = None,
    watch_path: Optional[str] = None,
    description: Optional[str] = None,
) -> dict:
    """创建定时任务。

    ``schedule`` 与 ``url-ping`` 的 URL 在落盘与注册前先校验，非法输入直接抛
    ``ValueError``，不会留下半创建的任务记录。
    """
    _ensure_dir()
    if schedule:
        _parse_schedule(schedule)
    if task_type == "url-ping" and url:
        _validate_action_url(url)
    task = {
        "name": name,
        "type": task_type,
        "command": command,
        "url": url,
        "keyword": keyword,
        "watch_path": watch_path,
        "schedule": schedule,
        "description": description,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_run": None,
        "last_status": None,
        "run_count": 0,
    }
    path = _task_file(name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False, indent=2)

    if schedule:
        _register_scheduled_task(name, schedule, command, task_type, url, keyword, watch_path)

    return task


def _validate_action_url(url: str) -> str:
    """校验计划任务 URL：只允许 http/https，且不得含引号、空白或控制字符。"""
    if not isinstance(url, str) or any(
        ch.isspace() or ch in "'\"" or ord(ch) < 0x20 for ch in url
    ):
        raise ValueError("任务 URL 不合法：不允许空白、引号或控制字符")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("任务 URL 必须是 http/https 地址")
    return url


def _register_scheduled_task(name, schedule, command, task_type, url, keyword, watch_path):
    """注册 Windows 任务计划程序。

    除经 ``_parse_schedule`` 白名单校验后只以固定片段进入脚本的 trigger 外，命令、
    任务名与描述等用户输入只通过子进程环境变量传入，脚本用 ``$env:...`` 读取，
    绝不把原文拼接进 PowerShell 脚本文本。
    """
    sanitized_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    safe_name = "Marvis_" + sanitized_name

    if task_type == "script" and command:
        exec_cmd = command
    elif task_type == "url-ping" and url:
        exec_cmd = (
            f'powershell -Command "Invoke-WebRequest -Uri \'{_validate_action_url(url)}\''
            " -UseBasicParsing | Select-Object StatusCode\""
        )
    elif task_type == "remind":
        message = (command or name).replace("'", "''")
        exec_cmd = (
            'powershell -Command "Add-Type -AssemblyName PresentationFramework; '
            f"[System.Windows.MessageBox]::Show('{message}', 'Marvis 提醒')\""
        )
    else:
        exec_cmd = (
            'python -c "from marvis.core.task_scheduler import run_task; '
            f"run_task('{sanitized_name}')\""
        )

    trigger = _parse_schedule(schedule)

    env_params = {
        "MARVIS_TASK_EXEC": exec_cmd,
        "MARVIS_TASK_NAME": safe_name,
        "MARVIS_TASK_DESC": f"Marvis auto task: {name}",
    }

    ps_script = f"""
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c ' + $env:MARVIS_TASK_EXEC)
$trigger = {trigger}
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $env:MARVIS_TASK_NAME -Action $action -Trigger $trigger -Settings $settings -Description $env:MARVIS_TASK_DESC -Force
"""
    run_powershell_env(ps_script, env_params, timeout=15)


def list_tasks() -> list[dict]:
    """列出所有任务"""
    _ensure_dir()
    tasks = []
    for f in os.listdir(TASK_DIR):
        if f.endswith(".json"):
            with open(os.path.join(TASK_DIR, f), "r", encoding="utf-8") as fh:
                tasks.append(json.load(fh))
    return tasks


def get_task(name: str) -> Optional[dict]:
    """获取单个任务"""
    path = _task_file(name)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def delete_task(name: str) -> bool:
    """删除任务（包括 Windows 任务计划程序中的注册）。

    计划任务「不存在」视为已删除；其它注销失败返回 ``False`` 并保留任务记录，
    避免计划任务仍在触发而调用方以为已删除。
    """
    path = _task_file(name)
    safe_name = "Marvis_" + "".join(c if c.isalnum() or c in "-_" else "_" for c in name)

    _, stderr, returncode = run_powershell_env(
        f"Unregister-ScheduledTask -TaskName '{safe_name}' -Confirm:$false",
        {},
        timeout=10,
    )
    if returncode != 0 and not _unregister_missing_task(stderr):
        return False

    if os.path.isfile(path):
        os.remove(path)
        return True
    return False


def _unregister_missing_task(stderr: str) -> bool:
    """计划任务注销失败是否仅因为任务已不存在。"""
    text = (stderr or "").lower()
    return any(marker in text for marker in _TASK_NOT_FOUND_MARKERS)


def run_task(name: str) -> dict:
    """手动执行任务"""
    task = get_task(name)
    if not task:
        return {"error": f"任务不存在: {name}"}

    result = {"task": name, "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "status": "unknown"}

    try:
        task_type = task["type"]
        if task_type == "script" and task.get("command"):
            proc = subprocess.run(
                task["command"], shell=True, capture_output=True, text=True,
                encoding="utf-8", timeout=60,
            )
            result["status"] = "success" if proc.returncode == 0 else "failed"
            result["output"] = proc.stdout[:500]
            result["error"] = proc.stderr[:200] if proc.stderr else None

        elif task_type == "url-ping" and task.get("url"):
            resp = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Invoke-WebRequest -Uri '{task['url']}' -UseBasicParsing -TimeoutSec 10).StatusCode"],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            result["status"] = "success" if "200" in resp.stdout else "failed"
            result["output"] = f"HTTP {resp.stdout.strip()}"

        elif task_type == "remind":
            msg = task.get("command", name)
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Add-Type -AssemblyName PresentationFramework; "
                 f"[System.Windows.MessageBox]::Show('{msg}', 'Marvis 提醒')"],
                capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            result["status"] = "success"
            result["output"] = f"提醒: {msg}"

        elif task_type == "file-watch" and task.get("watch_path"):
            wp = task["watch_path"]
            if os.path.isdir(wp):
                files = []
                for f in os.listdir(wp):
                    fp = os.path.join(wp, f)
                    if os.path.isfile(fp):
                        st = os.stat(fp)
                        files.append({
                            "name": f, "size": st.st_size,
                            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        })
                result["status"] = "success"
                result["output"] = f"监控目录 {wp}: {len(files)} 个文件"
                result["files"] = files
    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)

    # 更新任务记录
    task["last_run"] = result["time"]
    task["last_status"] = result["status"]
    task["run_count"] = task.get("run_count", 0) + 1
    with open(_task_file(name), "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False, indent=2)

    return result
