"""Where a session's client meets what Durin does not own: the client and commands its run laid in
its folder, the verbs only that run knows, the Python its shell's container or computer gives it,
and the links its agent may leave there (``durin.session.lab_cli.configure``)."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import venv
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from durin import _json as json
from durin.session import lab_cli, rmd, session_program

TEXT, FLAG = {"type": "string"}, {"type": "boolean"}


def verb(name: str, required: tuple[str, ...] = (), **properties: dict) -> dict:
    schema = {"type": "object", "properties": properties, "required": list(required)}
    return {"name": name, "description": f"{name}.", "inputSchema": schema}


# A verb no release of Durin names, and those a reader knows with no listing, as runs list them.
AUDIT = verb("audit", ("target", "request_id"), target=TEXT, request_id=TEXT, strict=FLAG)
KNOWN = (
    verb("grade", ("commit", "request_id", "why"), commit=TEXT, request_id=TEXT, why=TEXT),
    verb("work", ("command", "why"), command=TEXT, why=TEXT, cores={"type": "integer"}),
    verb("result", request_id=TEXT, wait=FLAG),
    verb("status"),
    verb("cancel", ("request_id", "why"), request_id=TEXT, why=TEXT),
    verb("post", ("text",), text=TEXT, to=TEXT, refs={"type": "array", "items": TEXT}),
    verb("board", about=TEXT, json=FLAG),
)
LISTING = [*KNOWN, AUDIT]
# The interpreter this one's virtual environment was made from, which is in none.
BASE = Path(getattr(sys, "_base_executable", sys.executable))
LAB = session_program.Lab(
    network=session_program.Network.of("off"),
    readable=(),
    environment={"PYTHONPATH": "src"},
    cpu_percent=100,
    memory_bytes=2**30,
)


@contextmanager
def session(answer: Callable[[dict], dict]) -> Iterator[Path]:
    """The socket of a session that lists ``LISTING`` and answers each other call by ``answer``."""
    # A socket's whole path holds 104 characters at most on a Mac.
    with (
        tempfile.TemporaryDirectory(prefix="client-", dir="/tmp") as folder,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        address = Path(folder) / "socket"
        listener.bind(str(address))
        listener.listen()

        def serve() -> None:
            while True:
                connection, _ = listener.accept()
                with connection, connection.makefile("rb") as stream:
                    if not (line := stream.readline()):
                        return
                    call = json.loads(line)
                    said = {"tools": LISTING} if call["operation"] == "tools" else answer(call)
                    reply = {"call_id": call["call_id"], **said}
                    connection.sendall(json.dumps(reply).encode() + b"\n")

        serving = threading.Thread(target=serve)
        serving.start()
        try:
            yield address
        finally:
            with socket.socket(socket.AF_UNIX) as last:
                last.connect(str(address))
            serving.join(10)


def ran(directory: Path, lab: session_program.Lab, command: str) -> str:
    """What ``command`` prints in the lab's shell, its stderr among it, as a transcript has it."""
    done = subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=directory / "lab",
        env=session_program.shell(lab, directory),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert done.returncode == 0, done.stdout
    return done.stdout


def held(folder: Path) -> dict[str, bytes | str]:
    """What ``folder`` holds, no link followed: each file's bytes, and where each link leads."""
    return {
        str(path.relative_to(folder)): os.readlink(path) if path.is_symlink() else path.read_bytes()
        for path in folder.rglob("*")
        if path.is_symlink() or path.is_file()
    }


@pytest.fixture
def directory(tmp_path) -> Path:
    """A session's folder, with its lab's."""
    (tmp_path / "session" / "lab").mkdir(parents=True)
    return tmp_path / "session"


def test_a_shell_runs_the_client_and_commands_its_run_laid_with_no_durin_there(directory, tmp_path):
    """A run changes its verbs' client with no release of Durin: what it laid is what its agent's
    Python imports and its shell runs, from where the agent cannot write it, and it needs nothing
    else of Durin's. A run that lays none has this release's."""
    tools = directory / "tools"
    tools.mkdir()
    for name, module in (("rmd.py", rmd), ("lab_cli.py", lab_cli)):
        first = "from __future__ import annotations\n"
        source = Path(module.__file__).read_text()
        assert first in source
        marked = source.replace(first, f"{first}import sys\nsys.stderr.write('its {name}\\n')\n")
        (tools / name).write_text(marked)
    with session(lambda call: {"asked": call["operation"]}) as address:
        lab = replace(LAB, socket=address)
        client = lab_cli.configure(directory, lab)
        for name in ("rmd.py", "lab_cli.py"):
            assert (client / name).read_bytes() == (tools / name).read_bytes()
        assert f" -I {client / 'lab_cli.py'} {client} status " in (client / "status").read_text()
        said = "its lab_cli.py\nits rmd.py\n"
        assert ran(directory, lab, "status") == f'{said}{{"asked":"status"}}\n'
        imported = ran(directory, lab, "python3 -c 'import rmd; print(rmd.__file__)'")
        assert imported == f"its rmd.py\n{client / 'rmd.py'}\n"

        # With no package of ours on its path (``-S``), and none in a folder that holds it.
        alone = shutil.copytree(client, tmp_path / "alone")
        python = [sys.executable, "-I", "-S"]
        absent = subprocess.run([*python, "-c", "import durin"], capture_output=True, text=True)
        assert "No module named 'durin'" in absent.stderr
        done = subprocess.run(
            [*python, str(alone / "lab_cli.py"), str(alone), "status"],
            capture_output=True,
            text=True,
        )
        assert (done.stdout, done.stderr) == ('{"asked":"status"}\n', said)

        shutil.rmtree(tools)
        lab_cli.configure(directory, lab)
        assert (client / "rmd.py").read_bytes() == Path(rmd.__file__).read_bytes()
        assert not (client / "lab_cli.py").exists()
        assert ran(directory, lab, "status") == '{"asked":"status"}\n'


def test_a_verb_no_release_names_is_a_command_and_reads_back_by_its_listing(directory):
    """A run's new verb is typed, answered and read in its transcript as it was asked, the request
    it made among it, with no word of it in Durin."""
    heard = []

    def answer(call):
        heard.append(call)
        return {"request_id": "scope:req-7", "state": "done"}

    with session(answer) as address:
        lab = replace(LAB, socket=address)
        lab_cli.configure(directory, lab)
        # The flag before the word that is no value of it, which only its listing says.
        commands = ("audit --strict src/main.py", "audit src/main.py --strict")
        printed = [ran(directory, lab, command) for command in commands]
    listing = lab_cli.read_tools(directory)
    for command, output, call in zip(commands, printed, heard, strict=True):
        assert (call["target"], call["strict"]) == ("src/main.py", True)
        assert "[audit] scope:req-7 accepted\n" in output
        [operation] = lab_cli.operations(command, output, False, tools=listing)
        assert operation["tool"] == "audit" and operation["error"] is None
        assert operation["arguments"] == {
            "target": "src/main.py",
            "strict": True,
            "request_id": "req-7",
        }
        assert lab_cli.operations(command, output, False) == []


@pytest.mark.parametrize(
    ("command", "output"),
    [
        ("grade HEAD --why x && grade other --detach --why y", "[grade] s:a accepted\n" * 2),
        ("work --why x --cores 2 --detach -- make all", "[work] s:w runs on 2 cores, detached\n"),
        ("work --detach stray -- make", ""),
        ("result r-1 --wait; result --wait r-2; cancel r-3 --why slow", ""),
        ("post 'It holds.' --refs a,b; board --about scores; status", ""),
        ("sleep 5; ls | grep grade", "[audit] s:other accepted\n"),
    ],
)
def test_a_listing_reads_the_verbs_known_without_one_as_they_were_read(command, output):
    """A reader of an old session and of one that kept its listing says the same of one command."""
    read = lab_cli.operations(command, output, False)
    assert lab_cli.operations(command, output, False, tools=LISTING) == read
    assert lab_cli.posted(command, LISTING) == lab_cli.posted(command)


def _acp(command: str, output: str) -> list[dict]:
    update = {
        "sessionUpdate": "tool_call",
        "toolCallId": "one",
        "kind": "execute",
        "rawInput": {"command": command},
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": output}}],
    }
    message = {"method": "session/update", "params": {"update": update}}
    return [{"from": "agent", "message": message}]


def _claude(command: str, output: str) -> list[dict]:
    call = {"type": "tool_use", "id": "one", "name": "Bash", "input": {"command": command}}
    result = {"type": "tool_result", "tool_use_id": "one", "content": output}
    return [
        {"type": "assistant", "message": {"id": "m", "model": "claude-x", "content": [call]}},
        {"type": "user", "message": {"content": [result]}, "toolUseResult": {"stdout": output}},
    ]


def _codex(command: str, output: str) -> list[dict]:
    argv = ["/bin/bash", "-lc", command]
    item = {"id": "one", "type": "CommandExecution", "command": argv, "exit_code": 0}
    completed = {"type": "item_completed", "item": {**item, "aggregated_output": output}}
    return [{"type": "event_msg", "payload": completed}]


@pytest.mark.parametrize(
    ("place", "record"),
    [
        ("acp/session.jsonl", _acp),
        ("projects/lab/session.jsonl", _claude),
        ("sessions/2026/rollout-one.jsonl", _codex),
    ],
    ids=["acp", "claude", "codex"],
)
def test_each_harnesss_transcript_is_read_by_its_sessions_listing(directory, place, record):
    path = directory / "native-home" / place
    path.parent.mkdir(parents=True)
    rows = record("audit --strict main", "[audit] req-7 accepted\n")
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def read() -> list[tuple]:
        found = session_program.rollouts(directory)
        files = [(str(each.relative_to(directory)), each) for each in found]
        events = session_program.common_events(files, decode=session_program.decoder(directory))
        return [(e["tool"], e["arguments"]) for e in events if e["kind"] == "operation"]

    assert read() == []
    lab_cli.config(directory).mkdir()
    (lab_cli.config(directory) / lab_cli.LISTING).write_text(json.dumps(LISTING))
    assert read() == [("audit", {"target": "main", "strict": True, "request_id": "req-7"})]


def test_a_containers_own_interpreter_stays_first_and_imports_the_client(directory, tmp_path):
    """An image's Python is no virtual environment, and holds the task's libraries: the shell runs
    it, and not one of ours in its place."""
    image = tmp_path / "image" / "bin"
    image.mkdir(parents=True)
    (image / "python3").symlink_to(BASE)
    lab = replace(LAB, python=(image,))
    client = lab_cli.configure(directory, lab)
    program = "import rmd; print(rmd.__file__)"
    printed = ran(directory, lab, f"command -v python3; python3 -c '{program}'")
    assert printed == f"{image / 'python3'}\n{client / 'rmd.py'}\n"


@pytest.mark.parametrize("walled", [True, False], ids=["in a wall", "on a person's computer"])
def test_a_shared_environments_packages_and_the_client_are_imported_together(
    directory, tmp_path, walled
):
    """A virtual environment outside the session's folder is others' too: the shell's Python has
    its packages and the client, and nothing is written in it."""
    shared = tmp_path / "shared"
    venv.EnvBuilder(symlinks=True).create(shared)
    [packages] = shared.glob("lib/python*/site-packages")
    (packages / "theirs.py").write_text("WHAT = 'theirs'\n")
    before = held(shared)
    lab = replace(LAB, python=(shared / "bin",), walled=walled)
    client = lab_cli.configure(directory, lab)
    program = "import rmd, theirs; print(rmd.__file__, theirs.WHAT)"
    printed = ran(directory, lab, f"command -v python3; python3 -B -c '{program}'")
    assert printed == f"{client / 'python/bin/python3'}\n{client / 'rmd.py'} theirs\n"
    assert held(shared) == before


@pytest.mark.parametrize(
    ("link", "to"),
    [
        ("client", "."),
        ("client/rmd.py", "rmd.py"),
        ("client/lab_cli.py", "lab_cli.py"),
        ("client/status", "status"),
        ("client/tools.json", "tools.json"),
        ("client/python", "python"),
        ("python/lib/{version}/site-packages", "packages"),
        ("{home}/.local", "."),
        ("{home}/.profile", "status"),
        ("{home}/bash", "status"),
        ("tools/rmd.py", "rmd.py"),
        ("tools", "."),
    ],
)
@pytest.mark.parametrize("walled", [True, False], ids=["in a wall", "on a person's computer"])
def test_laying_the_client_follows_no_link_out_of_the_sessions_folder(
    directory, tmp_path, link, to, walled
):
    """The host lays it outside the agent's sandbox, over what an earlier turn left there: a link
    the agent made carries none of it to its person's files, and brings none of theirs in."""
    person = tmp_path / "person"
    for name in ("rmd.py", "lab_cli.py", "status", "tools.json", "packages/x.py", "python/y"):
        (person / name).parent.mkdir(parents=True, exist_ok=True)
        (person / name).write_text("the person's\n")
    before = held(person)
    version = "python{}.{}".format(*sys.version_info)
    planted = directory / link.format(home="tmp/home", version=version)
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.symlink_to(person / to)
    with session(lambda call: {}) as address:
        lab = replace(LAB, socket=address, python=(directory / "python/bin",), walled=walled)
        client = lab_cli.configure(directory, lab)
    assert held(person) == before
    assert (client / "rmd.py").read_bytes() == Path(rmd.__file__).read_bytes()
    assert not client.is_symlink() and b"the person's\n" not in held(client).values()


@pytest.mark.parametrize("link", ["tmp", "tmp/home"])
def test_a_session_whose_home_is_led_out_of_its_folder_is_refused(directory, tmp_path, link):
    person = tmp_path / "person"
    person.mkdir()
    (directory / link).parent.mkdir(exist_ok=True)
    (directory / link).symlink_to(person)
    with pytest.raises(ValueError, match="through a link"):
        lab_cli.configure(directory, LAB)
    assert list(person.iterdir()) == []
