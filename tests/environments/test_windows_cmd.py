import os
import time

import pytest

from minisweagent.environments.windows_cmd import WindowsCmdEnvironment
from minisweagent.exceptions import Submitted

pytestmark = pytest.mark.skipif(os.name != "nt", reason="cmd.exe is Windows only")


def test_multiline_heredoc_unicode_and_returncode(tmp_path):
    env = WindowsCmdEnvironment(cwd=str(tmp_path))
    command = (
        "python -c \"import sys; open('a.py', 'w', encoding='utf-8', newline='').write(sys.stdin.read())\" <<'EOF'\n"
        "print('합계', 100 % 7)\n"
        "EOF\n"
        "python a.py && exit /b 3"
    )
    assert env.execute({"command": command}) == {"output": "합계 2\n", "returncode": 3, "exception_info": ""}
    assert (tmp_path / "a.py").read_bytes() == "print('합계', 100 % 7)\n".encode()


def test_percent_escape_and_cwd_not_persistent(tmp_path):
    (tmp_path / "sub").mkdir()
    env = WindowsCmdEnvironment(cwd=str(tmp_path))
    assert env.execute({"command": "cd /d sub && echo 50%%"})["output"] == "50%\n"
    assert env.execute({"command": "cd"})["output"].strip() == str(tmp_path)


def test_timeout_kills_process_tree(tmp_path):
    env = WindowsCmdEnvironment(cwd=str(tmp_path), timeout=2)
    start = time.time()
    out = env.execute({"command": 'python -c "import time; time.sleep(30)"'})
    assert out["returncode"] == -1 and "timed out" in out["exception_info"] and time.time() - start < 15


def test_submit(tmp_path):
    with pytest.raises(Submitted) as e:
        WindowsCmdEnvironment(cwd=str(tmp_path)).execute(
            {"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT&& echo done"}
        )
    assert e.value.messages[0]["extra"]["submission"] == "done\n"
