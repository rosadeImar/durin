"""A lab's verbs as commands of its shell: durin's one command-line tool, over the one client of a
session's socket (``durin.session.rmd``), which its scripts import.

A lab's session answers each verb on its socket, and lists them with their schemas (``tools``).
Before a lab's turns, ``configure`` asks for that listing, keeps it in the session's client's
configuration (``LISTING``), which its shell's PATH holds, lays the client there for its shell's
Python (``rmd.py``), and writes there a command of each verb's name that runs this file:
``PYTHON -I lab_cli.py CONFIG VERB ARGUMENT...``. A verb's schema is its command (``parser``): its
first required argument, or else the request_id it may take, is positional (``grade COMMIT``,
``result REQUEST_ID``), every other a flag (``--why``), a yes-or-no one taking no value and a list
one given once for each item, its items separated by commas or both (``--refs a,b`` is ``--refs a
--refs b``), and ``--help`` says the verb's description. A request_id it requires beside its first
argument names the request it makes, and the tool names it and writes the name on stderr as its
session accepts it, ``[grade] ID accepted`` or ``[work] ID runs on …``, by which a reader of its
program's record names the request (``requests``). A commit a grade names, such as ``HEAD``, is its
full hash in the lab's own clone, which the tool reads there.

It prints the reply starting with what waits for the lab that it has not read (``waiting``), so that
a ``| head`` keeps it, in the reply's own form: a board's text after its line, and the rest as JSON,
its first key (a JSON reader of the output reads it as the session's document), on one line where no
terminal reads it, so that no indentation fills a transcript; but a work job's result, which ends as
an attached work command ends (``rmd._ended``). A reply that accepts the request it named, pending,
is waited for: the tool asks ``result`` for it with ``wait``, which holds until its result is saved,
and prints that, unless ``--detach``, when the acceptance alone prints, its request_id read later
with ``result REQUEST_ID``, which ``--wait`` holds until it has its result. A result a reply hands
over is said taken (``READ``) only once the tool has shown it, so a command its lab's turn ends
before then leaves the result to its lab's wake. It exits 0 when the answer is done, pending or
read, and 1 when it is refused or failed. A reader of its stdout that has gone, as ``| head`` goes,
ends nothing: what is left to print goes nowhere, and the command lays its files and ends with its
own status, saying of no result printed after that that it showed it.

``work`` is the one verb whose command is no form of its schema (``work``): ``work [--why WHY]
[--cores N] [--memory SIZE] [--at COMMIT] [--with PATH]... [--detach] -- COMMAND`` runs COMMAND on a
job over a commit, the lab's folder's or ``--at``'s (``rmd._Job``). Accepted, it says what waits for
the lab, as every reply does, and on how many cores, and stays: it prints what its job prints and
lays the files it made or changed as they come, and ends with its end line and the job's status.
With ``--detach`` it prints the acceptance and leaves; ``result REQUEST_ID`` then reads it, and once
its job has ended ends as the attached command would have, each time it is read, ``--wait`` holding
until then: what waits for the lab, the tail of what its job printed, its files laid, its end line,
its time its job's own, and its job's status.

``operations`` reads the verbs a shell command ran back from what a program recorded of it, for a
reader of transcripts: each verb with its arguments as the command typed them and the request it
made, by the line it wrote. It uses the standard library and Durin's own modules alone.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if __name__ == "__main__":
    # Durin's package, importable where this file is run alone with ``-I``: the one this file is in,
    # loaded from its own folder. A search of the folder that holds it finds none in a sandbox that
    # grants the package's folder alone, since Python lists a folder to find a package there. That
    # folder is still searched for what lies beside the package.
    package = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(package.parent))
    spec = importlib.util.spec_from_file_location(
        "durin", package / "__init__.py", submodule_search_locations=[str(package)]
    )
    assert spec is not None and spec.loader is not None
    sys.modules["durin"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules["durin"])

from durin.session import rmd

if TYPE_CHECKING:
    from durin.session.session_program import Lab

# A session's client's configuration, a folder of its session's, and in it Git's remote helper for a
# lab's island repository (the run's shared Git repository, of which each of its labs has a clone),
# which Git runs for the `origin` a lab's clone names.
CONFIG, GIT = "client", "git-remote-durin"
ORIGIN = "durin::island"
# The same helper by the name a run started before 2.0.0 gives its clones' `origin`
# (`rosa-local::island`), from code of its own that it keeps to its end: laid too, so that its labs
# push and fetch on a computer of 2.0. The name goes in 2.1.
GIT_BEFORE = "git-remote-rosa-local"
# Where a lab on a person's computer pushes its `HEAD` through its `ORIGIN` as it ends
# (`durin.computer.host`), in the island repository, which takes it once: by its session's folder's
# name, its proposal id, since a lab's own name may hold a space and no ref may.
ENDS = "refs/ends/"
# What its client keeps in its configuration, and says and hears on its socket, which it owns.
SETTINGS, LISTING, READ = rmd.SETTINGS, rmd.LISTING, rmd.READ
PUSHED, ENDED, _SHELLS_OWN = rmd.PUSHED, rmd.ENDED, rmd._SHELLS_OWN
# The verbs a reader of a transcript knows by name, each by its positional argument, and those
# whose request the tool names.
POSITIONAL: Mapping[str, str | None] = {
    "grade": "commit",
    "work": None,
    "result": "request_id",
    "status": None,
    "cancel": "request_id",
    "post": "text",
    "board": None,
}
NAMES = frozenset({"grade", "work"})
# A verb's name as the session's listing gives it, which names a command of its shell.
_VERB = re.compile(r"[a-z][a-z0-9_-]*")
# The flags a reader knows take no value.
_SWITCHES = frozenset({"wait", "diff", "detach", "help"})
# Words before a command that leave it the command: a shell's reserved words and grouping.
_BEFORE = frozenset({"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time"})
_PUNCTUATION = ";&|()\n"
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def config(directory: Path) -> Path:
    """The configuration of a session's client, which its shell's PATH holds: a folder of its
    session's, read-only in its lab's container."""
    return directory / CONFIG


def configure(directory: Path, lab: Lab, shell: Collection[str] = ()) -> Path:
    """A session's client before its turns, written by trusted code: its configuration
    (``config``). It holds the client itself, ``rmd.py``, which its shell's Python imports
    (``_importable``), and its settings. They name the session's socket of a lab that has one and,
    for a lab that has work (``Lab.cores``), what a work command reads: the lab's folder, the most
    cores its work holds, the names of the lab's own variables its shell is given, its PATH among
    them, which a work command's job takes as the shell has them, and of what else its shell holds,
    those its job is not given: what the room gives it, its proxy's whatever its network, and what
    its program sets there (``shell``, its record's, by name or by a prefix ending in ``*``).
    Beside them, for a lab with a socket, are ``GIT``, the program Git runs for the lab's clone's
    ``ORIGIN`` (and, as ``GIT_BEFORE``, for an older run's clone), which frames Git on the session's
    socket (``session_mcp --git``), so that the lab pushes to and fetches from the island repository
    through its session; and a command of each verb its session lists on the socket (``tools``),
    with the listing, which run the lab's tool (``durin.session.lab_cli``). It asks on the socket,
    so a caller that serves the socket's calls in its own loop runs it in a thread."""
    from durin import _json as json
    from durin.session import session_mcp, session_program

    # A login shell, whose system's profile sets a PATH of its own, reads the lab's from its home.
    session_program.profile(lab, directory)

    document: dict[str, Any] = {}
    if lab.socket is not None:
        document["socket"] = str(lab.socket)
    if lab.cores is not None:
        own = {*lab.environment, "PATH"}
        # What the room and its program give its shell beside the lab's own (``rmd._variables``).
        room = {*session_program.shell(lab, directory), *session_program.proxy_environment()}
        document["work"] = {
            "folder": str((directory / "lab").resolve()),
            "cores": lab.cores,
            "variables": sorted(own),
            "given": [*sorted(room - own), *shell],
        }
    folder = config(directory)
    folder.mkdir(exist_ok=True)
    shutil.copyfile(rmd.__file__, folder / "rmd.py")
    _importable(lab, directory)
    (folder / SETTINGS).write_text(json.dumps(document) + "\n", encoding="utf-8")
    if lab.socket is None:
        return folder
    python = (sys.executable, "-I")
    framer = (*python, session_mcp.__file__, "--bridge", str(lab.socket), "--git")
    commands_ = {GIT: framer, GIT_BEFORE: framer}
    listing = session_mcp._call(str(lab.socket), "tools", {})["tools"]
    (folder / LISTING).write_text(json.dumps(listing) + "\n", encoding="utf-8")
    tool_file = str(Path(__file__).resolve())
    for tool in listing:
        if not _VERB.fullmatch(str(tool["name"])):
            raise ValueError(f"the session lists a verb no command may be named: {tool['name']!r}")
        commands_[tool["name"]] = (*python, tool_file, str(folder), tool["name"])
    for name, words in commands_.items():
        (folder / name).write_text(f'#!/bin/sh\nexec {shlex.join(words)} "$@"\n')
        (folder / name).chmod(0o755)
    return folder


def _importable(lab: Lab, directory: Path) -> None:
    """``import rmd`` in the lab's shell whatever its PYTHONPATH: a file naming the client's
    configuration (``rmd.pth``) where each Python of its shell looks for packages. Where the
    session already owns its virtual environment inside ``directory``, the file sits in its
    ``site-packages``; where it runs a shared interpreter outside ``directory`` (which, when itself
    a virtual environment, ignores ``HOME``), a thin session virtual environment in the client's
    configuration chains that interpreter's packages with ``rmd.pth``; and in a wall ``HOME`` holds
    it too for any base Python called by path. Nothing is laid outside the session's folder: not in
    an interpreter others share, nor through a link its lab made."""
    from durin.session import session_program

    top = directory.resolve()
    chosen = lab.python[0] if lab.python else Path(sys.executable).parent
    root = chosen.parent
    packages = [
        each
        for each in root.glob("lib/python*/site-packages")
        if each.resolve().is_relative_to(top)
    ]
    lines = [str(config(directory).absolute())]
    overlay = config(directory) / "python"
    if not packages and overlay.resolve().is_relative_to(top):
        exe = chosen / "python3" if (chosen / "python3").exists() else Path(sys.executable)
        base = exe.resolve()
        cfg = root / "pyvenv.cfg"
        if cfg.is_file():
            for raw in cfg.read_text(encoding="utf-8").splitlines():
                key, _, value = raw.partition("=")
                candidate = Path(value.strip()) / exe.name
                if key.strip() == "home" and candidate.is_file():
                    base = candidate.resolve()
        shared = sorted(root.glob("lib/python*/site-packages")) if cfg.is_file() else []
        version = (
            shared[0].parent.name
            if shared
            else next(
                (each.name for each in (root / "lib").glob("python3.*") if each.is_dir()),
                "python{}.{}".format(*sys.version_info),
            )
        )
        (overlay / "bin").mkdir(parents=True, exist_ok=True)
        for name in dict.fromkeys(("python", "python3", version)):
            link = overlay / "bin" / name
            link.unlink(missing_ok=True)
            link.symlink_to(base)
        system_sites = "false" if shared else "true"
        (overlay / "pyvenv.cfg").write_text(
            f"home = {base.parent}\ninclude-system-site-packages = {system_sites}\n",
            encoding="utf-8",
        )
        overlay_site = overlay / "lib" / version / "site-packages"
        overlay_site.mkdir(parents=True, exist_ok=True)
        overlay_lines = [
            *(f"import site; site.addsitedir({str(each.resolve())!r})" for each in shared),
            *lines,
        ]
        (overlay_site / "rmd.pth").write_text("\n".join(overlay_lines) + "\n", encoding="utf-8")
    if lab.walled:
        home = Path(session_program.shell(lab, directory)["HOME"])
        versions = {"python{}.{}".format(*sys.version_info), *(p.parent.name for p in packages)}
        packages += [home / ".local/lib" / version / "site-packages" for version in versions]
    for path in (each / "rmd.pth" for each in packages):
        if path.resolve().is_relative_to(top):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _command(
    prog: str, description: str | None, meant: Mapping[str, str], usage: str | None = None
):
    """A refusal that names a flag, one left out say, says what it is for, as the listing does."""
    import argparse

    class Command(argparse.ArgumentParser):
        def error(self, message: str):
            said = [f"{flag}: {words}" for flag, words in meant.items() if flag in message]
            super().error("\n".join([message, *said]))

    return Command(prog=prog, description=description, usage=usage)


def parser(tool: Mapping[str, Any]):
    """A verb's command, from its listing: the parser, and the request_id the tool names, if the
    verb makes a request."""
    schema = tool["inputSchema"]
    properties, required = schema["properties"], list(schema.get("required", ()))
    first = required[0] if required else "request_id" if "request_id" in properties else None
    names = "request_id" if "request_id" in required and first != "request_id" else None
    # What each flag is for, by its spellings as a refusal names it.
    meant: dict[str, str] = {}

    command = _command(tool["name"], tool.get("description"), meant)
    for name, value in properties.items():
        kind, words = value.get("type"), value.get("description")
        typed = int if kind == "integer" else str
        if name == names:
            continue
        if name == first:
            command.add_argument(
                name, nargs=None if name in required else "?", type=typed, help=words
            )
            continue
        flags = dict.fromkeys((f"--{name}", f"--{name.replace('_', '-')}"))
        if words:
            meant["/".join(flags)] = words
        if kind == "boolean":
            command.add_argument(*flags, dest=name, action="store_true", default=None, help=words)
        elif kind == "array":
            command.add_argument(
                *flags,
                dest=name,
                action="extend",
                type=_items,
                help=f"{words} Given once for each item, or as items separated by commas.",
            )
        else:
            command.add_argument(
                *flags, dest=name, type=typed, required=name in required, help=words
            )
    if names is not None:
        command.add_argument(
            "--detach",
            action="store_true",
            help="Print the request's acceptance, with its request_id, and leave it to run: "
            "result REQUEST_ID --wait waits for its result later.",
        )
    return command, names


def _items(word: str) -> list[str]:
    """The items one word of a list flag gives: those it holds separated by commas."""
    return [item.strip() for item in word.split(",") if item.strip()]


# Whether the reader of this command's stdout has gone (``_out``): what it has printed since
# reached no one.
_reader_gone = False


def _out(text: str) -> None:
    """``text`` on stdout. A reader that has gone, as ``| head`` goes, ends nothing: the command
    goes on to lay its files and ends with its own status."""
    global _reader_gone
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except BrokenPipeError:
        rmd._silence(sys.stdout)
        _reader_gone = True


def _printed(reply: Mapping[str, Any]) -> None:
    """A reply as the lab reads it, starting with what waits for it, in the reply's own form: a
    board's reply, which is text, with its line, and a reply that is JSON with its first key, on one
    line where no terminal reads it."""
    rest = {key: value for key, value in reply.items() if key not in {"call_id", "board"}}
    if isinstance(reply.get("board"), str):
        _out(f"{rmd._waiting(reply)}{reply['board']}\n")
        rest.pop("waiting", None)
    elif "waiting" in rest:
        rest = {"waiting": rest.pop("waiting"), **rest}
    form = {"indent": 2} if sys.stdout.isatty() else {"separators": (",", ":")}
    _out(f"{json.dumps(rest, ensure_ascii=False, **form)}\n")


class _Command(rmd._Script):
    """A command as who asks: of the session its configuration names, told in a command's words, and
    what its job prints its own output."""

    via = None
    RUNS = (
        "[work] {id} runs on {cores} cores; what it prints and the files it makes follow here. "
        "Ending this command leaves it running: result {id} reads it and lays its files once it "
        "has ended (--wait waits for that), cancel {id} --why WHY stops it.\n"
    )
    DETACHED = (
        "[work] {id} runs on {cores} cores, detached: result {id} reads it and lays its files once "
        "it has ended (--wait waits for that).\n"
    )
    AGAIN = (
        "[work] Its job began again (attempt {attempt}); what it prints follows from its start.\n"
    )
    LEFT = (
        "[work] {id} is still running (not cancelled): end your turn to wake on it, or run "
        "result {id} --wait.\n"
    )
    END = "[work] Its job ended"

    def __init__(self, settings: Mapping[str, Any]) -> None:
        self.settings = settings
        self.again()

    def address(self) -> str:
        return self.settings["socket"]

    def show(self, stdout: str, stderr: str) -> None:
        _out(stdout)
        rmd._tell(stderr)

    @property
    def gone(self) -> bool:
        return _reader_gone


def main(argv: Sequence[str]) -> int:
    configuration, verb, words = Path(argv[1]), argv[2], list(argv[3:])
    listing = json.loads((configuration / LISTING).read_text(encoding="utf-8"))
    settings = json.loads((configuration / SETTINGS).read_text(encoding="utf-8"))
    tool = next(tool for tool in listing if tool["name"] == verb)
    try:
        return (work if verb == "work" else _asked)(settings, tool, words)
    except (OSError, ValueError) as error:
        rmd._tell(f"{verb}: the session's socket: {type(error).__name__}: {error}\n")
        return 1


def _asked(settings: Mapping[str, Any], tool: Mapping[str, Any], words: Sequence[str]) -> int:
    """A verb whose schema is its command, asked and its reply printed: the command's status."""
    verb, (command, names) = tool["name"], parser(tool)
    given = vars(command.parse_args(words))
    detach = given.pop("detach", False)
    arguments = rmd._given(**given)
    if names is not None:
        arguments[names] = rmd._named()
    if isinstance(arguments.get("commit"), str):
        # A name the clone does not know goes as it is, for its session to refuse in its words.
        arguments["commit"] = rmd._commit(arguments["commit"]) or arguments["commit"]
    with rmd._Call(settings["socket"], verb, arguments, None) as asked:
        reply = asked.said()
        named = reply.get("request_id") if names is not None and "error" not in reply else None
        if named is not None:
            rmd._tell(f"[{verb}] {named} accepted\n")
        if named is None or detach or reply.get("state") != "pending":
            return _replied(settings, verb, reply, asked)
    _printed(reply)
    with rmd._Call(settings["socket"], "result", {"request_id": named, "wait": True}, None) as held:
        return _replied(settings, verb, held.said(), held)


def _replied(
    settings: Mapping[str, Any], verb: str, reply: Mapping[str, Any], asked: rmd._Call
) -> int:
    """A verb's last reply, shown, and its result then said taken: the command's status. A work
    job's result, once its job has ended, ends as an attached work command does: what it printed,
    the tail of its logs here, its files laid, its end line and its job's status; a pending one
    names no output, and prints as any reply."""
    if verb == "result" and "work" in settings and ENDED[1] in reply:
        log = reply.get("log_tail") or ""
        ended = {**reply, "stdout": log if log.strip() else ""}
        seconds = (reply.get("usage") or {}).get("allocated_seconds")
        folder = settings["work"]["folder"]
        status = rmd._ended(_Command(settings), ended, seconds, folder)["exit_code"]
    else:
        _printed(reply)
        status = 1 if "error" in reply or reply.get("state") in {"failed", "unknown"} else 0
    # A result printed to a reader that had gone was shown to no one, as a command that outlives its
    # lab's turn finds: it says nothing, and the result is left to its lab's wake.
    if not _reader_gone:
        asked.taken()
    return status


# The usage of the work verb, which the tool builds itself rather than from its schema.
WORK_USAGE = "work [--cores N] [--memory SIZE] [--at COMMIT] [--with PATH]... [--detach] -- COMMAND"


def _work_parser(tool: Mapping[str, Any]):
    import argparse

    schema = tool.get("inputSchema", {})
    properties = schema.get("properties", {})
    listed = "why" in properties
    usage, why = WORK_USAGE, None
    if listed:
        flag = "--why WHY" if "why" in schema.get("required", ()) else "[--why WHY]"
        usage = WORK_USAGE.replace("work", f"work {flag}", 1)
        why = properties["why"].get("description") or "Why run this command?"
        why += ' For example, work --why "Check whether the smaller cache saves memory" -- ./bench'
    command = _command("work", tool.get("description"), {"--why": why} if listed else {}, usage)
    command.add_argument("--why", help=why if listed else argparse.SUPPRESS)
    command.add_argument("--cores", type=int, help="The cores its job holds: 1 unless given.")
    command.add_argument(
        "--memory",
        metavar="SIZE",
        help="The memory its job may hold, 8G say: your work's most unless given.",
    )
    command.add_argument(
        "--at",
        metavar="COMMIT",
        help="Run it over this commit of your clone (a hash, a branch, a tag) instead of your "
        "folder: its job has the commit's files, each --with as it stands here over them, and "
        "what it makes or changes comes back here, at its path in your folder.",
    )
    command.add_argument(
        "--with",
        dest="with_",
        action="append",
        default=[],
        metavar="PATH",
        help="A path its job has as it stands here whatever Git says of it: an ignored file, or "
        "one in a data or datasets folder, crosses only so. Given once for each path, or as paths "
        "separated by commas.",
    )
    command.add_argument(
        "--detach",
        action="store_true",
        help="Print the request's acceptance, with its request_id, and leave it to run: result "
        "REQUEST_ID reads its result later and, once it has ended, lays its files; --wait waits "
        "for that.",
    )
    command.add_argument("COMMAND", nargs="?", help="After --: the command, as its shell runs it.")
    return command


def work(settings: Mapping[str, Any], tool: Mapping[str, Any], words: Sequence[str]) -> int:
    """``work``: the command after ``--`` on a job of its own (``rmd._Job``)."""
    command = _work_parser(tool)
    split = words.index("--") if "--" in words else len(words)
    asked, typed = command.parse_args(list(words[:split])), list(words[split + 1 :])
    if asked.COMMAND is not None or not typed:
        command.error("give the command after --")
    # One word is a shell's line as it is; more are words, quoted for it.
    line = typed[0] if len(typed) == 1 else shlex.join(typed)
    # One path whose name holds a comma is still one.
    paths = [[word] if os.path.lexists(word) else _items(word) or [""] for word in asked.with_]
    try:
        job = rmd._Job(
            _Command(settings),
            tool,
            line,
            why=asked.why,
            cores=asked.cores,
            memory=asked.memory,
            at=asked.at,
            with_paths=[path for each in paths for path in each],
            detach=asked.detach,
        )
    except rmd.Refused as refused:
        command.error(str(refused))
    try:
        job.stage({})
        said = job.done()
    except rmd.Refused as refused:
        rmd._tell(f"{refused}\n")
        return 1
    except KeyboardInterrupt:
        return 130  # as a shell says SIGINT
    if asked.detach:
        _printed(said)
        return 0
    return said["exit_code"]


def sent_back(said: Any) -> list[tuple[dict[str, Any], str, Iterable[str]]]:
    """What a line of a work command's call, or a reply, names of what its job made (``PUSHED``,
    ``ENDED``): each place it gives, as the document that holds it, the key that names the place
    there and the names of the files under it."""
    if not isinstance(said, dict):
        return []
    pushed = said.get("pushed")
    if isinstance(pushed, dict):
        place, names = PUSHED
        return [(pushed, place, pushed.get(names) or ())] if pushed.get(place) else []
    place, names = ENDED
    return [(said, place, said.get(names) or ())] if said.get(place) else []


# A here-document's start, and the word that ends it.
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _unwritten(command: str) -> str:
    """A shell command less the bodies of its here-documents, which are text it writes and runs
    no verb of: code in one that calls a function `work` is no work command."""
    kept, ends = [], []
    for line in command.split("\n"):
        if ends:
            if line.strip() == ends[0]:
                ends.pop(0)
            continue
        kept.append(line)
        ends = [found[2] for found in _HEREDOC.finditer(line)]
    return "\n".join(kept)


def invocations(command: str, names: Collection[str] = POSITIONAL) -> list[tuple[str, list[str]]]:
    """The verbs a shell command runs, in the order it names them, each with the words it was
    given: a simple command whose first word, past assignments and a shell's reserved words, is
    one of ``names`` (a verb's, ``POSITIONAL``), outside any here-document's body. A command its
    shell could not split names none."""
    try:
        lexer = shlex.shlex(_unwritten(command), posix=True, punctuation_chars=_PUNCTUATION)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    found: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    start = True
    for token in tokens:
        if not token.strip(_PUNCTUATION):
            current, start = None, True
            continue
        if current is not None:
            current.append(token)
        elif start and (token in _BEFORE or _ASSIGNMENT.match(token)):
            continue
        elif start and token in names:
            current = []
            found.append((token, current))
        start = False
    return found


def arguments(verb: str, words: Sequence[str]) -> dict[str, Any]:
    """A verb's arguments as its words typed them, for a reader: its positional argument by its
    name, each flag by its name, its value the word after it (a list flag's last) or true where
    none follows or it takes none."""
    found: dict[str, Any] = {}
    positional = POSITIONAL.get(verb)
    rest = list(words)
    while rest:
        word = rest.pop(0)
        if word == "--":
            break  # the words of a command work runs
        if word.startswith("--") and len(word) > 2:
            name, _, value = word[2:].partition("=")
            name = name.replace("-", "_")
            if value or "=" in word:
                found[name] = value
            elif name in _SWITCHES or not rest or rest[0].startswith("--"):
                found[name] = True
            else:
                found[name] = rest.pop(0)
        elif positional is not None and positional not in found:
            found[positional] = word
    return found


def posted(command: str) -> list[str]:
    """What a shell command posted on its lab's board: the text of each ``post`` it runs."""
    return [
        str(arguments(verb, words).get("text") or "")
        for verb, words in invocations(command)
        if verb == "post"
    ]


# The line ``grade`` and ``work`` each write on stderr as their session accepts the request they
# make (``main``, ``work``), by which a reader names the request of a command.
_ACCEPTED = re.compile(r"^\[(grade|work)\] (\S+) (?:accepted\r?$|runs on )", re.MULTILINE)


def requests(output: str) -> dict[str, list[str]]:
    """The requests a command's ``grade`` and ``work`` verbs made, by verb, in the order its output
    holds the line each wrote as its session accepted it, each by the name its tool gave it
    (``named``), its session's scope left out. A verb its session refused writes none."""
    found: dict[str, list[str]] = {}
    for verb, name in _ACCEPTED.findall(output):
        found.setdefault(verb, []).append(name.rpartition(":")[2])
    return found


def operations(command: str, output: str, failed: bool) -> list[dict[str, Any]]:
    """The verbs a shell call ran, as a reader of transcripts takes a grade tool's call: each
    one's ``tool``, its ``arguments`` as typed with, for a ``grade`` or a ``work``, the request
    it made, its ``result`` the call's whole output, and its ``error`` that output where the call
    failed. Each request is named by the lines its verbs wrote as their session accepted them
    (``requests``), a verb's in their order where its output holds one for each of its kind, and
    else none, since a wrong name would join it to another's job."""
    found = []
    accepted, kinds = requests(output), Counter(verb for verb, _ in invocations(command))
    taken: Counter[str] = Counter()
    for verb, words in invocations(command):
        typed = arguments(verb, words)
        if verb in NAMES:
            if len(accepted.get(verb, ())) == kinds[verb]:
                typed["request_id"] = accepted[verb][taken[verb]]
            taken[verb] += 1
        found.append(
            {
                "tool": verb,
                "arguments": typed,
                "result": {"content": [{"type": "text", "text": output}]},
                "error": output if failed else None,
            }
        )
    return found


if __name__ == "__main__":
    sys.exit(main(sys.argv))
