"""mini-swe-agent's prompt + single shell tool, for Windows cmd.exe, in one file (standard library only).

For a chat platform that already parses tool calls and runs them on your PC.

    python mini_cmd_tool.py instruction     print the agent Instruction (paste into the Instruction field)
    python mini_cmd_tool.py tool            print the tool definition (OpenAI function-calling JSON)
    python mini_cmd_tool.py run "dir"       run one command and print the tool result
    python mini_cmd_tool.py serve [PORT]    HTTP server: POST /cmd {"command": "..."} -> tool result (JSON)

Or import it:  from mini_cmd_tool import run_cmd  and return run_cmd(command) unchanged as the tool result.

Settings: environment variables MINI_WORKDIR (folder every command starts in, default: current folder)
and MINI_TIMEOUT (seconds per command, default 60).

Based on mini-swe-agent (https://github.com/SWE-agent/mini-swe-agent), MIT License,
Copyright (c) 2025 Kilian A. Lieret and Carlos E. Jimenez:
config/mini.yaml (prompt, observation format) and models/utils/actions_toolcall.py (tool), bash -> cmd.exe.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WORKDIR = os.environ.get("MINI_WORKDIR") or os.getcwd()
TIMEOUT = int(os.environ.get("MINI_TIMEOUT", "60"))
ENV = os.environ | {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "GIT_PAGER": "cat", "PAGER": "cat"}

TOOL = {
    "type": "function",
    "function": {
        "name": "cmd",
        "description": "Execute a cmd.exe command",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "The cmd.exe command to execute"}},
            "required": ["command"],
        },
    },
}

INSTRUCTION = r'''You are a helpful assistant that can interact with a computer.

The user's message describes the issue to solve.

You can execute cmd.exe commands (Windows) and edit files to implement the necessary changes.

## Recommended Workflow

This workflow should be done step-by-step so that you can iterate on your changes and any possible problems.

1. Analyze the codebase by finding and reading relevant files
2. Create a script to reproduce the issue
3. Edit the source code to resolve the issue
4. Verify your fix works by running your script again
5. Test edge cases to ensure your fix is robust
6. Submit your changes and finish your work by issuing the following command: `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`.
   Do not combine it with any other command. <important>After this command, you cannot continue working on this task.</important>

## Command Execution Rules

You are operating in an environment where

1. You issue at least one command
2. The system executes the command(s) in a subshell
3. You see the result(s)
4. You write your next command(s)

Each response should include:

1. **Reasoning text** where you explain your analysis and plan
2. At least one tool call with your command

**CRITICAL REQUIREMENTS:**

- Your response SHOULD include reasoning text explaining what you're doing
- Your response MUST include AT LEAST ONE cmd tool call
- Directory or environment variable changes are not persistent. Every action is executed in a new cmd.exe process.
- However, you can prefix any action with `set MY_ENV_VAR=MY_VALUE&& cd /d C:\path\to\working\dir && ...` or write/load environment variables from files
- The shell is cmd.exe, NOT bash: there is no cat, sed, grep, find, head or tail. Use Python (always installed) or the commands below.
- Your command is run as a .bat file: write `%%` for a literal `%`. Multi-line commands are allowed.
- Bash-style heredocs are supported for feeding text to a command's stdin: a line ending in `<<'EOF'`, the text, then a line `EOF`.
- Never run interactive commands (editors, pagers, prompts). Use `git --no-pager ...`.
- Submit your changes and finish your work by issuing the following command: `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`.
  Do not combine it with any other command. <important>After this command, you cannot continue working on this task.</important>

Example of a CORRECT response:
<example_response>
I need to understand the structure of the repository first. Let me check what files are in the current directory to get a better understanding of the codebase.

[Makes cmd tool call with {"command": "dir"} as arguments]
</example_response>

<system_information>
Windows
</system_information>

## Useful command examples

### Find files and search code:

```bat
git ls-files "*.py" && git grep -n "def load_config"
```

Outside a git repository: `dir /s /b *.py` and `findstr /s /n /i "load_config" *.py`

### Create a new file:

```bat
python -c "import sys; open('newfile.py', 'w', encoding='utf-8', newline='').write(sys.stdin.read())" <<'EOF'
import numpy as np
hello = "world"
print(hello)
EOF
```

### Edit files (replace text that must occur exactly once):

```bat
python - <<'EOF'
p = 'filename.py'
s = open(p, encoding='utf-8', newline='').read()
nl = '\r\n' if '\r\n' in s else '\n'
old = """old_string""".replace('\n', nl)
new = """new_string""".replace('\n', nl)
assert s.count(old) == 1, f"expected 1 match, found {s.count(old)}"
open(p, 'w', encoding='utf-8', newline='').write(s.replace(old, new))
EOF
```

### View file content:

```bat
python -c "import sys; [print(f'{i:6}  {l}', end='') for i, l in enumerate(open(sys.argv[1], encoding='utf-8'), 1) if 10 <= i <= 20]" filename.py
```

### Any other command you want to run

```bat
anything
```
'''

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[ \t]*$")


def expand_heredocs(command: str, tmpdir: Path) -> str:
    """`cmd <<'EOF'` ... `EOF`  ->  `cmd < "tmpfile"` (cmd.exe has no heredocs)."""
    lines, out, i = command.splitlines(), [], 0
    while i < len(lines):
        line, i = lines[i], i + 1
        if not (m := HEREDOC.search(line)):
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


def format_observation(output: str, returncode: int, exception_info: str = "") -> str:
    """mini.yaml observation_template: full output under 10,000 chars, else head/tail + warning."""
    if len(output) < 10000:
        result = {"returncode": returncode, "output": output}
    else:
        result = {
            "returncode": returncode,
            "output_head": output[:5000],
            "output_tail": output[-5000:],
            "elided_chars": len(output) - 10000,
            "warning": "Output too long.",
        }
    if exception_info:
        result["exception_info"] = exception_info
    return json.dumps(result, ensure_ascii=False, indent=2)


def run_cmd(command: str) -> str:
    """Run one cmd.exe command (as a .bat, so multi-line works) and return the tool result string."""
    with tempfile.TemporaryDirectory() as tmp:
        bat = Path(tmp) / "action.bat"
        lines = ["@echo off", "chcp 65001 >nul", *expand_heredocs(command, Path(tmp)).splitlines(), ""]
        bat.write_text("\r\n".join(lines), encoding="utf-8", newline="")
        p = subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(bat)],
            cwd=WORKDIR,
            env=ENV,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            output, _ = p.communicate(timeout=TIMEOUT)
            return format_observation(output, p.returncode)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            output, _ = p.communicate()
            return format_observation(output or "", -1, f"Command timed out after {TIMEOUT} seconds and was killed.")


def is_submitted(result: str) -> bool:
    """True when the agent issued `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` (task done)."""
    r = json.loads(result)
    return r["returncode"] == 0 and r.get("output", "").lstrip().startswith("COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/cmd":
            return self.send_error(404)
        command = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["command"]
        body = run_cmd(command).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    match sys.argv[1:]:
        case ["instruction"]:
            print(INSTRUCTION)
        case ["tool"]:
            print(json.dumps(TOOL, indent=2))
        case ["run", command]:
            print(run_cmd(command))
        case ["serve", *port]:
            server = ThreadingHTTPServer(("127.0.0.1", int(port[0]) if port else 8765), Handler)
            print(f"POST http://127.0.0.1:{server.server_port}/cmd  (workdir: {WORKDIR}, timeout: {TIMEOUT}s)")
            server.serve_forever()
        case _:
            print(__doc__)
