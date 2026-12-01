# Copy-paste setup: mini-swe-agent prompts + one cmd.exe tool

> All three parts below are also in a single file, [`windows/mini_cmd_tool.py`](../windows/mini_cmd_tool.py) (Python 3.10+, standard library only): `python mini_cmd_tool.py instruction`, `tool`, `run "<command>"`, `serve [port]`.

For a chat platform that already parses tool calls and runs them on your PC.
You only need three things from mini-swe-agent. Everything below is from upstream
`src/minisweagent/config/mini.yaml` (tool-calling mode, the default `mini`) and
`src/minisweagent/models/utils/actions_toolcall.py`, with bash replaced by cmd.exe.

| # | Where it goes | What |
|---|---|---|
| 1 | Agent **Instruction** | Section 1 |
| 2 | Agent **tool definition** | Section 2 (exactly one tool) |
| 3 | Your Python that runs the tool | Section 3 (`run_cmd`, standard library only) |

Skills, sub-agents, hand-offs, chains: not used by mini-swe-agent. Leave them empty.
Open a new chat for every task and write the task as the first message.

## 1. Instruction

Upstream splits this into a one-line system prompt and a first user message (`instance_template`).
With a single Instruction field, put both together, as below. Lines that differ from upstream are
the cmd.exe-specific ones (rules 3–6 and the command examples).

````text
You are a helpful assistant that can interact with a computer.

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
````

## 2. Tool definition (exactly one tool)

Upstream `BASH_TOOL`, renamed to `cmd`. OpenAI function-calling format:

```json
{
  "type": "function",
  "function": {
    "name": "cmd",
    "description": "Execute a cmd.exe command",
    "parameters": {
      "type": "object",
      "properties": {
        "command": {
          "type": "string",
          "description": "The cmd.exe command to execute"
        }
      },
      "required": ["command"]
    }
  }
}
```

If the platform wants a bare JSON Schema, use only the `parameters` object; name `cmd`, description `Execute a cmd.exe command`.

## 3. Python: run the command and format the result

Call `run_cmd(command)` with the tool call's `command` argument and return the string it gives
**unchanged** as the tool result. It reproduces upstream's tool-call observation format
(`returncode` + `output`; above 10,000 characters only the first and last 5,000 are kept, with
`elided_chars` and a warning — this is what makes the model narrow its searches).

```python
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

WORKDIR = r"C:\path\to\repo"  # folder every command starts in
TIMEOUT = 60  # seconds per command; the whole process tree is killed after that
ENV = os.environ | {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "GIT_PAGER": "cat", "PAGER": "cat"}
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
    with tempfile.TemporaryDirectory() as tmp:
        bat = Path(tmp) / "action.bat"
        lines = ["@echo off", "chcp 65001 >nul", *expand_heredocs(command, Path(tmp)).splitlines(), ""]
        bat.write_text("\r\n".join(lines), encoding="utf-8", newline="")
        p = subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(bat)],
            cwd=WORKDIR, env=ENV, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        try:
            output, _ = p.communicate(timeout=TIMEOUT)
            return format_observation(output, p.returncode)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            output, _ = p.communicate()
            return format_observation(output or "", -1, f"Command timed out after {TIMEOUT} seconds and was killed.")
```

Example with FastAPI:

```python
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

class CmdCall(BaseModel):
    command: str

@app.post("/cmd")
def cmd(call: CmdCall) -> str:
    return run_cmd(call.command)
```

When the output's first line is `COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`, the task is done.

Upstream also limits steps (`step_limit`) and stops after 3 malformed responses in a row; if your
platform has a max-steps / max-iterations setting, set it (e.g. 100).

## License

From mini-swe-agent, MIT License, Copyright (c) 2025 Kilian A. Lieret and Carlos E. Jimenez.
