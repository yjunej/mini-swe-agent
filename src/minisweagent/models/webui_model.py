"""Relay model: a human carries messages between mini-swe-agent and a chat web UI.

Use this when the LM is only reachable through a chat interface (no API).
Each step, the message to send is printed (and copied to the clipboard on Windows);
you paste it into the web UI, copy the LM's full reply, and press Enter.
The web UI conversation holds the real context, so only new messages are sent each step.
"""

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from rich.console import Console
from rich.rule import Rule

from minisweagent.exceptions import FormatError
from minisweagent.models import GLOBAL_MODEL_STATS
from minisweagent.models.utils.actions_text import format_observation_messages, parse_regex_actions
from minisweagent.models.utils.content_string import get_content_string

console = Console(highlight=False)


class WebUIModelConfig(BaseModel):
    model_name: str = "webui"
    action_regex: str = r"```mswea_bash_command\s*\n(.*?)\n```"
    """Regex to extract the action from the LM's output."""
    send_system_message: bool = False
    """Prepend the system message to the first message. Keep False if it is set as the web UI's instruction."""
    clipboard: bool = os.name == "nt"
    """Copy outgoing messages to and read replies from the clipboard (Windows only)."""
    format_error_template: str = "{{ error }}"
    observation_template: str = (
        "{% if output.exception_info %}<exception>{{output.exception_info}}</exception>\n{% endif %}"
        "<returncode>{{output.returncode}}</returncode>\n<output>\n{{output.output}}</output>"
    )
    multimodal_regex: str = ""


def _powershell(script: str) -> str:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, check=True
    ).stdout.decode("utf-8", errors="replace")


def clipboard_get() -> str:
    return _powershell("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); Get-Clipboard -Raw")


def clipboard_set(text: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        _powershell(f"Set-Clipboard -Value ([IO.File]::ReadAllText('{f.name}', [Text.Encoding]::UTF8))")
    finally:
        Path(f.name).unlink()


class WebUIModel:
    def __init__(self, **kwargs):
        self.config = WebUIModelConfig(**kwargs)
        self._n_sent = 0

    def _outgoing(self, messages: list[dict]) -> str:
        if len(messages) < self._n_sent:  # new run
            self._n_sent = 0
        roles = {"user", "system"} if self.config.send_system_message else {"user"}
        new, self._n_sent = messages[self._n_sent :], len(messages)
        return "\n\n".join(get_content_string(m) for m in new if m.get("role") in roles)

    def _receive(self, sent: str) -> str:
        if not self.config.clipboard:
            from minisweagent.agents.utils.prompt_user import _multiline_prompt

            console.print("[bold yellow]Paste the LM's full reply (Esc, then Enter to submit):[/bold yellow]")
            return _multiline_prompt()
        while True:
            console.input("[bold yellow]Copy the LM's full reply, then press Enter...[/bold yellow]")
            reply = clipboard_get().strip()
            if reply and reply != sent.strip():
                return reply
            console.print("[red]Clipboard still holds the outgoing message. Copy the LM's reply first.[/red]")

    def query(self, messages: list[dict[str, str]], **kwargs) -> dict:
        sent = self._outgoing(messages)
        console.print(Rule("Send this to the web UI"))
        console.print(sent, markup=False)
        console.print(Rule())
        if self.config.clipboard:
            clipboard_set(sent)
            console.print("[green]Copied to clipboard.[/green]")
        content = self._receive(sent)
        GLOBAL_MODEL_STATS.add(0.0)
        extra = {"cost": 0.0, "response": content, "timestamp": time.time()}
        try:
            actions = parse_regex_actions(
                content, action_regex=self.config.action_regex, format_error_template=self.config.format_error_template
            )
        except FormatError as e:
            e.messages[0]["extra"].update(extra)
            console.print("[red]Format error: the reply is sent back with instructions.[/red]")
            raise
        console.print(Rule("Running"))
        console.print(actions[0]["command"], markup=False)
        return {"role": "assistant", "content": content, "extra": {"actions": actions, **extra}}

    def format_message(self, **kwargs) -> dict:
        return kwargs

    def format_observation_messages(
        self, message: dict, outputs: list[dict], template_vars: dict | None = None
    ) -> list[dict]:
        return format_observation_messages(
            outputs,
            observation_template=self.config.observation_template,
            template_vars=template_vars,
            multimodal_regex=self.config.multimodal_regex,
        )

    def get_template_vars(self, **kwargs) -> dict[str, Any]:
        return self.config.model_dump()

    def serialize(self) -> dict:
        return {
            "info": {
                "config": {
                    "model": self.config.model_dump(mode="json"),
                    "model_type": f"{self.__class__.__module__}.{self.__class__.__name__}",
                },
            }
        }
