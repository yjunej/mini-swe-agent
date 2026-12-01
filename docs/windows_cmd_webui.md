# mini-swe-agent on Windows cmd.exe with a chat web UI

This fork adds two small pieces to [mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent) so it can be used when

- commands must run in **Windows cmd.exe**, and
- the LM is only reachable through a **chat web UI** (no API key), so a human relays messages.

Everything else — the agent loop (`DefaultAgent`), the prompts, the observation format, the
format-error handling and the submit signal — is upstream mini-swe-agent. The goal is to get the
same behavior as `mini_textbased.yaml`, with only the transport and the shell swapped.

| Piece | File | What it does |
|---|---|---|
| Relay model | `src/minisweagent/models/webui_model.py` (`model_class: webui`) | Prints the next message for the web UI (and copies it to the clipboard), waits for you to copy the LM's reply, parses the single action from it |
| cmd environment | `src/minisweagent/environments/windows_cmd.py` (`environment_class: windows_cmd`) | Runs each action as a temporary `.bat` (multi-line OK), UTF-8 output, bash-style heredocs, kills the whole process tree on timeout |
| Config | `src/minisweagent/config/mini_windows_cmd.yaml` | `mini_textbased.yaml` with bash-specific parts rewritten for cmd.exe |

## 1. Install (once)

Requires Python 3.10+ and git.

```bat
git clone https://github.com/yjunej/mini-swe-agent.git
cd mini-swe-agent
python -m venv .venv
.venv\Scripts\activate
pip install -e .
```

## 2. Set up the web UI agent (once)

Put the text below into the web UI's **Instruction** (system prompt) field. It is the `system_template`
of `mini_windows_cmd.yaml`, unchanged.

````text
You are a helpful assistant that can interact with a Windows computer through cmd.exe.

Your response must contain exactly ONE code block tagged mswea_cmd_command with ONE command (or commands connected with && or ||).
Include a THOUGHT section before your command where you explain your reasoning process.
Format your response as shown in <format_example>.

<format_example>
Your reasoning and analysis here. Explain why you want to perform the action.

```mswea_cmd_command
your_command_here
```
</format_example>

Failure to follow these rules will cause your response to be rejected.
````

Nothing else is needed:

- **Skills:** none. mini-swe-agent has no skills. The task-specific instructions (workflow, rules,
  command examples) are sent automatically as the first chat message (`instance_template`).
- **Sub-agents, hand-offs, chains:** not used. mini-swe-agent is a single agent with one linear conversation.

If your web UI has no Instruction field, set `model.send_system_message: true` (see section 5) and
the system prompt is sent together with the first message instead.

## 3. Run a task

Open **cmd.exe** in the repository you want the agent to work on:

```bat
C:\path\to\mini-swe-agent\.venv\Scripts\activate
set MSWEA_CONFIGURED=true
mini -c mini_windows_cmd.yaml -t "Describe the bug or task here"
```

(`MSWEA_CONFIGURED=true` skips the first-run API key wizard, which is not needed here.)

Then loop:

1. The terminal prints **"Send this to the web UI"** and copies that text to the clipboard.
2. Open a **new chat** in the web UI for each task, paste (Ctrl+V), and send.
3. When the LM answers, copy its **whole reply** (THOUGHT and code block; no need to select only the code).
4. Press **Enter** in the terminal. The action is parsed, printed under **"Running"**, and executed.
5. Repeat. The next message (the command's output) is already on the clipboard.

The run ends when the LM issues `echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT`, after 3 format errors
in a row, or after `step_limit` (100) steps. The trajectory is saved (path printed at the end).

Only paste what the terminal gives you, unchanged. Do not summarize or trim outputs: the output
format and the "output too long" warning are what make the LM narrow its searches step by step.

If the reply has zero or several code blocks, nothing is executed and a format-error message is put
on the clipboard instead. Send that like any other message.

To stop at any time: Ctrl+C. Commands run with your user's permissions and are not sandboxed; read
the command before pressing Enter if the repository matters.

## 4. What changed vs. upstream `mini_textbased.yaml`

| Upstream (bash) | This config (cmd.exe) | Why |
|---|---|---|
| "interact with a computer" | "interact with a Windows computer through cmd.exe" | The LM must know which shell it has |
| code block tag `mswea_bash_command` | `mswea_cmd_command` | Tag names the shell |
| `cd` / env vars not persistent | same, with cmd syntax (`set X=1&& cd /d ...`) | Same rule |
| — | rule: no cat/sed/grep/find/head/tail; use Python or the listed commands | LMs default to bash tools |
| — | rule: action runs as `.bat`, write `%%` for `%` | Batch-file parsing |
| — | rule: heredocs supported (`<<'EOF'` … `EOF`) | Lets the LM write multi-line file content the way it would in bash |
| — | rule: no interactive commands, `git --no-pager` | A pager would hang the step |
| `ls -la` example | `dir` | — |
| `cat <<'EOF' > newfile.py` | `python -c "...write(sys.stdin.read())" <<'EOF'` | No `cat` |
| `sed -i 's/old/new/'` | Python heredoc that replaces text occurring exactly once (keeps CRLF/LF) | No `sed` |
| `nl -ba file \| sed -n '10,20p'` | Python one-liner printing numbered lines 10–20 | No `nl`/`sed` |
| — | find/search: `git ls-files`, `git grep -n`; `dir /s /b`, `findstr /s /n` | No `find`/`grep` |
| `step_limit: 0`, `cost_limit: 3`, `mode: confirm` | `step_limit: 100`, `cost_limit: 0`, `agent_class: default` | No API cost to track; a human already sees each reply before pressing Enter |
| "too long" warning mentions head/tail/sed | mentions the view example, git grep/findstr/dir | Same intent, cmd tools |

The workflow (analyze → reproduce → fix → verify → edge cases → submit), the observation template
(`<returncode>`, `<output>`, 10,000-char limit with head/tail and warning) and the format-error
template are otherwise identical.

## 5. Options

Override any value with `-c`, e.g. `mini -c mini_windows_cmd.yaml -c environment.timeout=120 -t "..."`.

| Key | Default | Meaning |
|---|---|---|
| `model.send_system_message` | `false` | `true` if the web UI has no Instruction field |
| `model.clipboard` | `true` on Windows | `false`: no clipboard; copy the printed text yourself and paste the reply into the terminal (Esc, then Enter to submit) |
| `environment.timeout` | `60` | Seconds per command; the whole process tree is killed after that |
| `environment.cwd` | current folder | Folder every command starts in |
| `agent.step_limit` | `100` | Maximum LM replies per task |

## 6. Verified

On Windows 11 with Python 3.11:

- `tests/environments/test_windows_cmd.py`: multi-line action, heredoc, Korean (UTF-8) text, `%%`,
  exit codes, `cd` not persisting, timeout killing a child process, submit signal.
- `tests/models/test_webui_model.py`: only new messages are relayed (also after a format error),
  `send_system_message`, CRLF replies from the clipboard.
- An end-to-end run with scripted replies, using the config's own command examples verbatim:
  `git ls-files`/`git grep` → numbered view → format error → Python heredoc edit on a CRLF file with
  Korean text (line endings and encoding kept) → verify → submit.
- Clipboard round trip with non-ASCII text.

Not verified: a full task with a real LM through a real web UI.

## License

mini-swe-agent is MIT licensed (see `LICENSE.md`, Copyright (c) 2025 Kilian A. Lieret and Carlos E. Jimenez).
The additions in this fork are under the same license.
