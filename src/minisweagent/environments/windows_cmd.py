"""Run actions with Windows cmd.exe.

Each action is written to a temporary .bat file, so multi-line actions work.
Bash-style heredocs (`command <<'EOF'` ... `EOF`) are supported: the body is written
to a temporary UTF-8 file and fed to the command's stdin.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from minisweagent.environments.local import LocalEnvironment, LocalEnvironmentConfig

_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[ \t]*$")


class WindowsCmdEnvironmentConfig(LocalEnvironmentConfig):
    env: dict[str, str] = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "GIT_PAGER": "cat", "PAGER": "cat"}


def expand_heredocs(command: str, tmpdir: Path) -> str:
    lines, out, i = command.splitlines(), [], 0
    while i < len(lines):
        line, i = lines[i], i + 1
        if not (m := _HEREDOC.search(line)):
            out.append(line)
            continue
        body = []
        while i < len(lines) and lines[i].strip() != m.group(2):
            body.append(lines[i])
            i += 1
        i += 1
        path = tmpdir / f"heredoc{len(out)}.txt"
        path.write_text("\n".join(body) + "\n", encoding="utf-8", newline="")
        out.append(f'{line[: m.start()]}< "{path}"')
    return "\n".join(out)


class WindowsCmdEnvironment(LocalEnvironment):
    def __init__(self, *, config_class: type = WindowsCmdEnvironmentConfig, **kwargs):
        super().__init__(config_class=config_class, **kwargs)

    def execute(self, action: dict, cwd: str = "", *, timeout: int | None = None) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            bat = Path(tmp) / "action.bat"
            script = expand_heredocs(action.get("command", ""), Path(tmp))
            bat.write_text(
                "\r\n".join(["@echo off", "chcp 65001 >nul", *script.splitlines(), ""]), encoding="utf-8", newline=""
            )
            cwd = cwd or self.config.cwd or os.getcwd()
            try:
                result = _run(bat, cwd, os.environ | self.config.env, timeout or self.config.timeout)
                output = {"output": result.stdout, "returncode": result.returncode, "exception_info": ""}
            except subprocess.TimeoutExpired as e:
                output = {
                    "output": e.output or "",
                    "returncode": -1,
                    "exception_info": f"An error occurred while executing the command: {e}",
                    "extra": {"exception_type": type(e).__name__, "exception": str(e)},
                }
        self._check_finished(output)
        return output


def _run(bat: Path, cwd: str, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    """Run the .bat; on timeout kill the whole process tree so no children are orphaned."""
    process = subprocess.Popen(
        ["cmd.exe", "/d", "/c", str(bat)],
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        stdout, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        stdout, _ = process.communicate()
        raise subprocess.TimeoutExpired(bat.name, timeout, output=stdout)
    return subprocess.CompletedProcess(str(bat), process.returncode, stdout=stdout)
