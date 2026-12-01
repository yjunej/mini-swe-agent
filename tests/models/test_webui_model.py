from minisweagent.config import get_config_from_spec
from minisweagent.models import get_model
from minisweagent.models.utils.actions_text import parse_regex_actions
from minisweagent.models.webui_model import WebUIModel


def test_outgoing_sends_only_new_user_messages():
    model = WebUIModel(clipboard=False)
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
    assert model._outgoing(msgs) == "task"
    msgs += [{"role": "user", "content": "format error"}]
    assert model._outgoing(msgs) == "format error"
    msgs += [{"role": "assistant", "content": "a"}, {"role": "user", "content": "obs"}]
    assert model._outgoing(msgs) == "obs"
    assert model._outgoing(msgs[:2]) == "task"


def test_send_system_message():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
    assert WebUIModel(clipboard=False, send_system_message=True)._outgoing(msgs) == "sys\n\ntask"


def test_windows_cmd_config_parses_crlf_reply():
    model = get_model(config=get_config_from_spec("mini_windows_cmd.yaml")["model"] | {"clipboard": False})
    assert isinstance(model, WebUIModel)
    reply = "THOUGHT: x\r\n\r\n```mswea_cmd_command\r\ndir\r\necho hi\r\n```\r\n"
    assert parse_regex_actions(reply, action_regex=model.config.action_regex, format_error_template="") == [
        {"command": "dir\r\necho hi"}
    ]
