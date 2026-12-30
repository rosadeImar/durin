"""A harness of ours, scripted: a small agent that speaks the Agent Client Protocol (ACP), and its
row (``ROW``), in this one file.

Run as a program (``python -I scripted_harness.py``), it is an ACP agent on its stdin and stdout, as
Cursor's ``cursor-agent acp`` and Hermes's ``hermes acp`` are: one client's process
(``durin.harness.acp``) for a turn. It opens a session or goes on with one it keeps in its folder,
replaying its history as a load does, and, with ``SCRIPTED_RESUME`` set, as it resumes one
(ACP's ``session/resume``), as Hermes does; it offers its model and its effort as the session's
options; it takes a client's system prompt (ACP's ``systemPrompt``) in place of its own instructions
(``INSTRUCTIONS``) or after them, in the modes ``SCRIPTED_SYSTEM_PROMPT`` says it offers (both
unless it says ``append`` or ``none``), and refuses one in a mode it does not offer, as ACP asks;
and for each message it is sent it holds the session's conversation with its model, which it
reaches as Anthropic's Messages API (the scripted Messages server), its instructions the request's
``system``. It asks its client's permission
before each tool its model calls, as an agent in its asking mode does, runs each ``shell`` call in
bash in the folder its session opened in and writes the file of each ``write`` call, says each as a
tool call and how it ended, and answers the message, with the turn's usage, once an answer calls
nothing, or with an error that says the status its model refused it with.

Imported, it is that harness's row and record (``ADAPTER``, ``durin.harness.acp.adapter``).
Production runs no part of it, and no production table lists it. The kit of every session program
(``verification/tests/research/test_research_adapter_kit.py``) stands it beside the table's by
replacing ``durin.harness.adapter.programs``, and holds the ACP driver, through it, to every promise
the table keeps. It runs from the one ``install`` lays where a computer finds a program
(``durin.harness.adapter.found``), its folder named by ``SCRIPTED_HOME`` and its model's address in
that folder's ``provider.json``, or in the variables a folder of the session's own is given
(``provided``). It has no sandbox or board.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from durin.harness import acp, acp_client
from durin.harness.adapter import Login

NAME = "Scripted"
# The name of its launcher, which the client of a turn starts.
COMMAND = "scripted"
# The word its models' names start with, and its own names of the models it runs, with their
# efforts.
PREFIX = "scripted:"
MODELS: Mapping[str, tuple[str, ...]] = {"one": ("low", "high")}
# The name a run gives its first model.
MODEL = f"{PREFIX}one"
# Its folder: the variable that names it, the file there that says where its model is, and the
# variables that say it in place of that file, which it keeps from its commands.
VARIABLE = "SCRIPTED_HOME"
PROVIDER = "provider.json"
_URL, _KEY = "SCRIPTED_URL", "SCRIPTED_API_KEY"
# Its own instructions, and the variable that says in which modes it takes a client's system prompt.
INSTRUCTIONS = "You are the scripted harness."
SYSTEM_PROMPT = "SCRIPTED_SYSTEM_PROMPT"
# The variable that has it take a session's resume, its history replayed as it does.
RESUME = "SCRIPTED_RESUME"
# A session's choices, and what it forgets, ignores or changes of them.
SETTINGS = "SCRIPTED_SETTINGS"
_TOOLS = [
    {
        "name": "shell",
        "description": "Run a shell command in the lab's folder.",
        "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}},
    },
    {
        "name": "write",
        "description": "Write a file of the lab's folder.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "text": {"type": "string"}},
        },
    },
]
# What its tools are, as ACP names their kinds.
_KINDS = {"shell": "execute", "write": "edit"}


class _Agent:
    """One ACP agent on stdin and stdout, its sessions kept in its folder."""

    def __init__(self, home: Path):
        self.home = home
        self.ids = 0
        self.settings = json.loads(os.environ.get(SETTINGS, "{}"))
        self.models = self.settings.get("models", MODELS)
        self.environment = {k: v for k, v in os.environ.items() if k not in (_URL, _KEY)}
        said = os.environ.get(SYSTEM_PROMPT, "override")
        self.modes = {"override": ("append", "override"), "append": ("append",), "none": ()}[said]

    def send(self, message: Mapping[str, Any]) -> None:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        sys.stdout.flush()

    def notify(self, session: str, update: Mapping[str, Any]) -> None:
        self.send({"method": "session/update", "params": {"sessionId": session, "update": update}})

    def ask(self, method: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        """Its client's answer to a request of its own."""
        self.ids += 1
        self.send({"id": f"agent-{self.ids}", "method": method, "params": dict(params)})
        for line in sys.stdin:
            message = json.loads(line)
            if message.get("id") == f"agent-{self.ids}" and "method" not in message:
                return message.get("result") or {}
        raise EOFError("its client went")

    def path(self, session: str) -> Path:
        return self.home / "sessions" / f"{session}.json"

    def saved(self, state: Mapping[str, Any]) -> None:
        self.path(state["id"]).parent.mkdir(parents=True, exist_ok=True)
        self.path(state["id"]).write_text(json.dumps(state), encoding="utf-8")

    def options(self, state: Mapping[str, Any]) -> list[dict[str, Any]]:
        names = self.settings.get("names", {})
        options = [
            {
                "id": "model",
                "name": "Model",
                "category": "model",
                "type": "select",
                "currentValue": state["model"],
                "options": [
                    {"value": model, "name": names.get(model, model)} for model in self.models
                ],
            }
        ]
        if efforts := self.models[state["model"]]:
            options.append(
                {
                    "id": "effort",
                    "name": "Effort",
                    "category": "thought_level",
                    "type": "select",
                    "currentValue": state["effort"],
                    "options": [{"value": effort, "name": effort} for effort in efforts],
                }
            )
        return options

    def told(self, params: Mapping[str, Any]) -> list[str] | None:
        """The system prompt a client opens a session with, its mode and its text, None where it
        gives none; refused in a mode this agent does not offer."""
        given = params.get("systemPrompt")
        if given is None:
            return None
        if given.get("mode") not in self.modes:
            raise _Failed({"code": -32602, "message": f"no system prompt in {given.get('mode')}"})
        return [given["mode"], "\n\n".join(block["text"] for block in given["content"])]

    def instructions(self, state: Mapping[str, Any]) -> str:
        """What a session's model is told as its system prompt: its own instructions, replaced by
        its client's or followed by them."""
        given = state.get("system")
        if given is None:
            return INSTRUCTIONS
        mode, text = given
        return text if mode == "override" else f"{INSTRUCTIONS}\n\n{text}"

    def serve(self) -> None:
        for line in sys.stdin:
            message = json.loads(line)
            if "method" not in message or "id" not in message:
                continue
            try:
                result = self.answer(message["method"], message.get("params") or {})
            except _Failed as failed:
                self.send({"id": message["id"], "error": failed.error})
            else:
                self.send({"id": message["id"], "result": result})

    def answer(self, method: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        if method == "initialize":
            prompts = {"mode": {"override": {}}} if "override" in self.modes else {}
            sessions = {
                **({"systemPrompt": prompts} if self.modes else {}),
                **({"resume": {}} if os.environ.get(RESUME) else {}),
            }
            if self.settings.get("opening"):
                sessions["options"] = {}
            if self.settings.get("closes"):
                sessions["close"] = {}
            return {
                "protocolVersion": acp_client.PROTOCOL,
                "agentCapabilities": {
                    "loadSession": True,
                    **({"sessionCapabilities": sessions} if sessions else {}),
                },
                "agentInfo": {"name": "scripted", "version": "1"},
                "authMethods": [],
            }
        if method in ("session/new", "session/options"):
            model = next(iter(self.models))
            state = {
                "id": str(uuid.uuid4()),
                "model": model,
                "effort": next(iter(self.models[model]), None),
            }
            if method == "session/options":
                return {"configOptions": self.options(state)}
            self.saved({**state, "cwd": params["cwd"], "system": self.told(params), "messages": []})
            return {"sessionId": state["id"], "configOptions": self.options(state)}
        state = json.loads(self.path(params["sessionId"]).read_text(encoding="utf-8"))
        if method in ("session/load", "session/resume"):
            # Its history first, as a load replays it.
            for message in state["messages"]:
                content = message["content"]
                texts = (
                    [content]
                    if isinstance(content, str)
                    else [block["text"] for block in content if block.get("type") == "text"]
                )
                kind = "user_message_chunk" if message["role"] == "user" else "agent_message_chunk"
                for text in texts:
                    self.notify(state["id"], {"sessionUpdate": kind, "content": _text(text)})
            if self.settings.get("forget"):
                state["effort"] = self.models[state["model"]][0]
            told = self.told(params)
            self.saved({**state, "cwd": params["cwd"], **({"system": told} if told else {})})
            return {"configOptions": self.options(state)}
        if method == "session/set_config_option":
            key, value = params["configId"], params["value"]
            if key != self.settings.get("ignore"):
                if key == "model":
                    model = self.settings.get("aliases", {}).get(value, value)
                    if model in self.models:
                        state["model"] = model
                        state["effort"] = next(iter(self.models[model]), None)
                elif value in self.models[state["model"]]:
                    state["effort"] = value
                    if changed := self.settings.get("on_effort"):
                        state["model"] = changed
            self.saved(state)
            options = self.options(state)
            self.notify(
                state["id"], {"sessionUpdate": "config_option_update", "configOptions": options}
            )
            return {"configOptions": options}
        if method == "session/close" and self.settings.get("closes"):
            return {}
        if method == "session/prompt":
            if updates := self.settings.get("updates"):
                for update in updates:
                    self.notify(state["id"], update)
                if error := self.settings.get("error"):
                    raise _Failed(error)
                return {"stopReason": "end_turn"}
            if changed := self.settings.get("during"):
                state["model"] = changed
                self.notify(
                    state["id"],
                    {"sessionUpdate": "config_option_update", "configOptions": self.options(state)},
                )
            told = "".join(block["text"] for block in params["prompt"] if "text" in block)
            return self.prompt(state, told)
        raise _Failed({"code": -32601, "message": f"no method {method}"})

    def prompt(self, state: dict[str, Any], told: str) -> Mapping[str, Any]:
        """A turn: its model asked until an answer calls nothing, each call its client allows
        run."""
        said = json.loads((self.home / PROVIDER).read_text()) if not os.environ.get(_URL) else {}
        url, key = os.environ.get(_URL, said.get("url")), os.environ.get(_KEY, said.get("key", ""))
        session, messages = state["id"], state["messages"]
        # Each message is kept as it comes, so that a turn its process did not finish goes on with
        # all it held.
        messages.append({"role": "user", "content": told})
        self.saved(state)
        used = dict.fromkeys(("input", "output", "read", "written"), 0)
        while True:
            body = {
                "model": state["model"],
                "max_tokens": 1024,
                "system": self.instructions(state),
                "messages": messages,
                "tools": _TOOLS,
            }
            request = urllib.request.Request(
                f"{url}/v1/messages",
                data=json.dumps(body).encode(),
                headers={"content-type": "application/json", "x-api-key": key},
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as reply:
                    answer = json.loads(reply.read())
            except urllib.error.HTTPError as error:
                self.saved(state)
                raise _Failed(
                    {
                        "code": -32603,
                        "message": f"HTTP {error.code}",
                        "data": {"status": error.code},
                    }
                ) from None
            usage = answer["usage"]
            used["input"] += usage["input_tokens"]
            used["output"] += usage["output_tokens"]
            used["read"] += usage.get("cache_read_input_tokens", 0)
            used["written"] += usage.get("cache_creation_input_tokens", 0)
            messages.append({"role": "assistant", "content": answer["content"]})
            self.saved(state)
            results = []
            for block in answer["content"]:
                if block.get("type") == "text":
                    self.notify(
                        session,
                        {"sessionUpdate": "agent_message_chunk", "content": _text(block["text"])},
                    )
                elif block.get("type") == "tool_use":
                    output, failed = self.call(state, block)
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block["id"],
                            "content": output,
                            "is_error": failed,
                        }
                    )
            if not results:
                return {
                    "stopReason": "end_turn",
                    "usage": {
                        "inputTokens": used["input"],
                        "outputTokens": used["output"],
                        "cachedReadTokens": used["read"],
                        "cachedWriteTokens": used["written"],
                        "totalTokens": sum(used.values()),
                    },
                }
            messages.append({"role": "user", "content": results})
            self.saved(state)

    def call(self, state: Mapping[str, Any], block: Mapping[str, Any]) -> tuple[str, bool]:
        """One tool call, said as ACP says one, run once its client allows it."""
        session, identity, name = state["id"], block["id"], block["name"]
        arguments = block.get("input") or {}
        kind = _KINDS.get(name, "other")
        title = arguments.get("command") if name == "shell" else arguments.get("path", name)
        call = {"toolCallId": identity, "title": str(title), "kind": kind, "rawInput": arguments}
        self.notify(session, {"sessionUpdate": "tool_call", **call, "status": "pending"})
        allowed = self.ask(
            "session/request_permission",
            {
                "sessionId": session,
                "toolCall": call,
                "options": [
                    {"optionId": "once", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "always", "name": "Always allow", "kind": "allow_always"},
                    {"optionId": "no", "name": "Reject", "kind": "reject_once"},
                ],
            },
        )
        outcome = allowed.get("outcome") or {}
        content: list[dict[str, Any]] = []
        raw: dict[str, Any] = {}
        if outcome.get("optionId") not in ("once", "always"):
            output, failed = "its user refused this call", True
        elif name == "shell":
            ran = subprocess.run(
                ["/bin/bash", "-c", arguments["command"]],
                cwd=state["cwd"],
                env=self.environment,
                capture_output=True,
                text=True,
                check=False,
            )
            output, failed = ran.stdout + ran.stderr, ran.returncode != 0
            raw = {"exit_code": ran.returncode}
        elif name == "write":
            target = Path(state["cwd"]) / arguments["path"]
            before = target.read_text(encoding="utf-8") if target.exists() else None
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(arguments["text"], encoding="utf-8")
            output, failed = f"wrote {arguments['path']}", False
            content.append(
                {
                    "type": "diff",
                    "path": str(target),
                    "oldText": before,
                    "newText": arguments["text"],
                }
            )
        else:
            output, failed = f"no tool {name}", True
        content.append({"type": "content", "content": _text(output)})
        self.notify(
            session,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": identity,
                "status": "failed" if failed else "completed",
                "content": content,
                "rawOutput": raw,
            },
        )
        return output, failed


class _Failed(Exception):
    def __init__(self, error: Mapping[str, Any]):
        super().__init__(error["message"])
        self.error = dict(error)


def _text(text: str) -> dict[str, str]:
    return {"type": "text", "text": text}


def _main() -> int:
    _Agent(Path(os.environ[VARIABLE])).serve()
    return 0


def install(folder: Path, command: str = COMMAND) -> Path:
    """Its installation at ``folder``, as a computer has a program: its launcher in ``bin``, named
    ``command``, and this file beside it; the launcher's path."""
    (folder / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(__file__, folder / "scripted_harness.py")
    launcher = folder / "bin" / command
    # Started as a program is, by no shell, so that it takes none of its commands' mark in its room
    # (``durin_ours.wall``'s shims).
    launcher.write_text(
        f"#!{sys.executable} -I\nimport runpy\n"
        f"runpy.run_path({str(folder / 'scripted_harness.py')!r}, run_name='__main__')\n"
    )
    launcher.chmod(0o755)
    return launcher


def _provided(folder: Path, session) -> dict[str, str]:
    """A folder of the session's own, which needs nothing laid in it: the provider its session was
    given, in the variables that say it."""
    if session.provider is None:
        raise ValueError("the scripted harness runs labs, on a provider it is given")
    return {_URL: session.provider.base_url, _KEY: session.provider.api_key}


# Its folder alone, which holds where its model is: it signs in nowhere.
ROW = acp.Harness(
    name=NAME,
    command=COMMAND,
    serve=(),
    prefix=PREFIX,
    login=Login(file=PROVIDER, model="", hosts=(), variable=VARIABLE),
    shell=(VARIABLE,),
    provided=_provided,
)
ADAPTER = acp.adapter(ROW)


if __name__ == "__main__":
    sys.exit(_main())
