"""``durin``, the one command of a computer that serves its person's runs' labs, the same on a
Mac and on Linux:

- ``durin setup [--code CODE] [--name NAME] [--wait SECONDS] [--json]``: pairs the computer
  where its key is missing or refused, by the setup ``CODE`` where the website gives one and it
  may pair (``pair.redeem``, no approval), else by its person's one browser step (``durin
  pair``); lays Git's credential helper for the Git host its key opens (``durin.rosadelmar.git``);
  adds missing harnesses for the chat running setup and the programs found on this computer
  (``_added``); serves as its person's service from its folders (``durin service
  on``); and reads the doctor while it fails on what passes by itself (the service starting, the
  relay out of reach) until ``--wait`` has gone, exiting with its code. It reads no stdin, which
  under ``curl | sh`` is the script, and says each step as it begins, a line, or with ``--json`` as
  ``{"event": "step", "step", "said"}``; a step that fails says why and that ``durin setup`` run
  again goes on from there, with ``--json`` as ``{"event": "failed", "error"}``;
- ``durin harness add``: choose an agent in a terminal (``_pick``). A script gives its word.
- ``durin harness [add WORD [--yes] [--sign-in WAY] [--login PATH]... [-- COMMAND...] | remove
  WORD]``: the harnesses this computer's agents run on (``durin.harness.harnesses``), each as it
  stands, one added, renewed or removed, on the login its person declares where they declare one;
  with ``--account NAME``, an account of the harness ``WORD`` added beside its person's own login,
  its folder ``--folder DIR`` or Durin's, signed in by ``--sign-in WAY`` there, or removed, each a
  setup of its own that its agents fail over to as one's plan's limit is reached;
- ``durin harness sign-in WORD WAY [--account NAME] [--headless]``: the harness ``WORD``, added
  already, signed in by one of its own ways on its own login or its account ``NAME``; with
  ``--headless``, with no person at this computer's screen (``harnesses.sign_in_headless``): each
  event a JSON line on stdout, ``{"event": "open_url" | "device_code" | "prompt" | "output" |
  "signed_in" | "error", ...}``, a link it opens opened nowhere but said, and each line of stdin
  given to its own command where its way is its terminal's, as a code its person pastes; exiting 0
  once it is signed in, else 1;
- ``durin status [--json]``: the doctor's reading, its service's beside it;
- ``durin update [--now] [on|off]``: the newer release the relay names to this computer's key,
  which a key durin carries signed, laid, one set aside here tried again, and left for its
  host, which starts no new turn for a few minutes and tries it once no lab is mid-turn
  (``durin.rosadelmar.update``), keeping it once it has connected and its doctor gets as far as
  before; at once where its service is not running, or its host is one the floor ended waiting to
  be started again (``host.floored``), or with
  ``--now``, which first says how many labs are mid-turn, each told its turn was cut as its service
  starts again to try it; where there is none it takes, why, and the website's one line that
  reinstalls the newest and keeps this computer's key (``site.reinstall``), for a durin too old for
  the relay whose newest release is signed by no key it carries; ``on``
  and ``off`` turn the host's own updates on and off: off, its host neither asks for one nor tries
  one this command laid, which ``--now`` and a version on trial do whatever they say;
- ``durin sandbox [on|off]``: where each harness's agents run here (``durin.computer.sandbox``),
  in the sandbox or outside it, and why; ``on`` and ``off`` turn the sandbox on and off, from each
  agent's next turn and job;
- ``durin doctor``, ``durin pair``, ``durin service on|off|status`` and ``durin host ARGS...``:
  each its module's (``durin.computer.doctor``, ``durin.rosadelmar.pair``,
  ``durin.computer.service``, ``durin.computer.host``), with its words: the last is how a run's
  machine starts its host (``durin.computer.carriage.Ours``).

Its folders are the service's unless named (``durin.computer.service.ROOT``, ``CACHE``), its setups
the harnesses its person added (``durin.harness.harnesses``), and its key is
``durin.rosadelmar.pair.KEY``.
"""

from __future__ import annotations

import argparse
import os
import shlex
import socket
import subprocess
import sys
import time
from pathlib import Path

from durin import _json as json
from durin.computer import doctor, host, sandbox, service
from durin.harness import adapter, harnesses
from durin.rosadelmar import git, pair, release, site, update
from durin.rosadelmar.relay import Unpaired, runs

# How often setup reads the doctor again while it waits for it to pass, and the checks it waits on:
# those that pass by themselves, a service that is starting and a relay out of reach a while. Any
# other asks the person for something.
POLL_SECONDS = 5.0
WAITED = (doctor.SERVICE_OFF, doctor.UNREACHED)
# How often a command run where no service serves asks whether a newer release is named to this
# computer, and the mark beside the releases of when it last asked.
NOTICE_SECONDS = 24 * 3600.0
ASKED = ".asked"


def _pair(argv: list[str] | None = None) -> None:
    """``pair``'s own command, then the service started again where it is on: one that ended on
    the refused key serves on the new one."""
    pair.main(argv)
    service.again()


# What setup and status take of each verb's own: the verbs that are a module's.
VERBS = {"doctor": doctor.main, "pair": _pair, "service": service.main, "host": host.main}


def paired(name: str, code: str | None, as_json: bool) -> Path:
    """This computer paired where its key is missing or refused, by the setup ``code`` where it may
    pair (``pair.redeem``, no approval), else by its person's one browser step, then Git's
    credential helper for the Git host its key opens laid (``git.configure``); its key's path.
    ``rosadelmar login`` is this alone, its service left as it is."""
    key = pair.KEY.expanduser()
    document = site.read(path=key.parent / site.KEPT.name).document
    if key.is_file():
        try:
            runs(document.relay, key.read_text().strip())
        except Unpaired as refused:
            if host.reason(str(refused)) != "outdated":
                aside = key.replace(key.with_suffix(".refused"))
                _step(as_json, "pair", f"key refused by the relay: set aside as {aside}")
        except (OSError, ValueError):
            pass  # A relay out of reach decides nothing about the key.
    if not key.is_file():
        page = document.site.rstrip("/")
        answer = None
        if code:
            _step(as_json, "pair", f"pairing as {name} by its setup code")
            answer = pair.redeem(code, name, page, key)
            if answer is None:
                _step(
                    as_json,
                    "pair",
                    "the setup code carries no right to pair this computer: approve it at the page",
                )
        if answer is None:
            answer = pair.pair(name, page, key, lines=as_json)
        pair.said(answer, key, lines=as_json)
    elif code:
        _step(as_json, "pair", f"keeping the key in {key}: the code is not used")
    if said := git.configure():
        _step(as_json, "git", said)
    return key


def setup(arguments: argparse.Namespace) -> int:
    """Pair where the key is missing or refused, by the setup code where it may pair, say the
    sign-in of the programs that need it, serve, and the doctor's code once it passes or the wait
    ends; each step said as it begins."""
    key = paired(arguments.name, arguments.code, arguments.json)
    folders = [Path(folder).expanduser().resolve() for folder in arguments.folders]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
    _added(arguments.json)
    _step(arguments.json, "service", "turning this computer's service on")
    service.on(service.arguments(*folders, key.resolve()))
    _step(arguments.json, "doctor", f"reading the doctor, for up to {arguments.wait:g} seconds")
    deadline = time.monotonic() + arguments.wait
    while True:
        report = doctor.check(key, True)
        if report.code not in WAITED or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)
    _said(report, arguments.json)
    return report.code


def _step(as_json: bool, step: str, words: str) -> None:
    """One step of setup as it begins: a plain line, or with ``as_json`` one an agent reads."""
    if as_json:
        print(json.dumps({"event": "step", "step": step, "said": words}), flush=True)
    else:
        print(f"rosadelmar: {words}", flush=True)


def _added(as_json: bool) -> None:
    """Add local ACP commands first, then fetch missing adapters for the chat running setup
    and the programs installed here. Say each refusal and go on to the doctor."""
    refused = harnesses.installed(sandbox.fence)
    for word, why in refused.items():
        _step(as_json, "harness", f"{word} is not added: {why}")
    chat = harnesses.chat(os.environ)
    for held in harnesses.known():
        word = held.word
        if word == chat:
            why = "the program you are using"
        elif word not in refused and any(adapter.where(name) for name in held.runs.values()):
            why = "which is on this computer"
        else:
            continue
        if harnesses.named_by(word) is not None:
            continue
        _step(as_json, "harness", f"adding {word}, {why}")
        try:
            harnesses.add(word, fence=sandbox.fence)
        except (harnesses.Refused, OSError) as error:
            _step(as_json, "harness", f"{word} is not added: {error}")


def _choice(names: list[str]) -> str:
    answer = input("Number, name or registry ID (Enter to cancel): ").strip()
    if not answer.isdecimal():
        return answer
    number = int(answer)
    if not 1 <= number <= len(names):
        raise ValueError(f"choose a number from 1 to {len(names)}")
    return names[number - 1]


def _pick() -> tuple[harnesses.Harness, harnesses.Checked] | None:
    """Use the same add as a script. Fetch nothing for the first menu, and keep the registry
    entry the person picked for the install. Custom commands are arguments, never shell code."""
    programs = {each.word: each.start for each in harnesses.added() if each.id is None}
    for each in harnesses.known():
        if command := harnesses.own(each):
            programs.setdefault(each.word, command)
        elif each.ids:
            programs.setdefault(each.word, ())
    names = sorted(programs, key=lambda name: (not programs[name], name))
    print("Add an agent")
    for index, name in enumerate(names, 1):
        source = "installed" if programs[name] else "ACP registry"
        print(f"  {index}. {name} ({source})")
    print(f"  {len(names) + 1}. Custom ACP command")
    print(f"  {len(names) + 2}. Browse all ACP agents")
    agents, approved = None, False
    try:
        word = _choice([*names, "/custom", "/registry"])
        if not word:
            return None
        if word in programs:
            command = programs[word]
            unfamiliar = False
        elif word in ("/custom", "custom"):
            word = input("Agent name (e.g. my-agent): ").strip()
            if not word:
                return None
            parts = shlex.split(input("ACP command (e.g. my-agent acp): "))
            if not parts:
                return None
            command = (os.path.expanduser(parts[0]), *parts[1:])
            unfamiliar = True
        else:
            print("Reading the ACP registry…", flush=True)
            listed = harnesses.registry()
            if word == "/registry":
                listed.sort(key=lambda agent: agent["name"].casefold())
                for index, agent in enumerate(listed, 1):
                    print(f"  {index}. {agent['name']} ({agent['id']})")
                word = _choice([agent["id"] for agent in listed])
                if not word:
                    return None
            entry = harnesses.find(word, listed)
            agents = [entry]
            word, command = entry["id"], ()
            unfamiliar = not any(word in each.ids for each in harnesses.known())
        if unfamiliar:
            print(harnesses.UNKNOWN.format(word=word))
            approved = input("Allow this agent? [y/N] ").strip().casefold() in ("y", "yes")
            if not approved:
                return None
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return harnesses.add(word, command, agents=agents, yes=approved, fence=sandbox.fence)


def harness(arguments: argparse.Namespace) -> int:
    """This computer's harnesses: each as it stands, with its accounts, one added, one removed, or
    one signed in; or, with ``--account``, one account of one."""
    if arguments.act == "sign-in":
        return signed_in(arguments)
    if arguments.account is not None:
        return _account(arguments)
    if arguments.act == "remove":
        harnesses.remove(arguments.word)
        print(f"rosadelmar: {arguments.word} is removed", flush=True)
        return 0
    if arguments.act == "add":
        if arguments.word is None:
            result = _pick()
            if result is None:
                print("Cancelled.")
                return 0
            added, said = result
        else:
            added, said = harnesses.add(
                arguments.word,
                arguments.command,
                yes=arguments.yes,
                login=arguments.login,
                fence=sandbox.fence,
            )
        if arguments.sign_in is not None:
            harnesses.sign_in(added.word, arguments.sign_in, fence=sandbox.fence)
            said = sandbox.checked(added)
        print(f"rosadelmar: {added.word} is added\n{doctor.stood(added, said)}", flush=True)
        return 0 if said.why is None else doctor.UNRUNNABLE
    here = [
        (each, name, sandbox.checked(each, name))
        for each in harnesses.added()
        for name in (None, *(account.name for account in harnesses.accounts(each)))
    ]
    if arguments.json:
        for each, name, said in here:
            row = {"word": each.word, "works": said.why is None, "why": said.why}
            row |= {"name": said.name or each.name, "version": said.version}
            row |= {} if name is None else {"account": name}
            print(json.dumps({**row, "models": list(said.models)}), flush=True)
    else:
        for each, name, said in here:
            word = each.word if name is None else f"{each.word}/{name}"
            stood = doctor.stood(each, said, name)
            print(f"{word}: " + stood.replace("\n", "\n     "))
        if not here:
            print(f"no harness is added: {doctor.ADD}")
    return 0


def signed_in(arguments: argparse.Namespace) -> int:
    """The harness ``WORD`` signed in by ``WAY`` on its own login or its ``--account``: by its
    person at this screen, as ``add --sign-in`` does, or ``--headless``, each event a JSON line on
    stdout and each line of stdin given to its own command (``harnesses.sign_in_headless``); 0
    once it is signed in, else 1."""
    if len(arguments.command) != 1 or arguments.login or arguments.yes or arguments.folder:
        raise ValueError("sign-in takes its harness's word and one way: sign-in WORD WAY")
    way = arguments.command[0]
    if not arguments.headless:
        harnesses.sign_in(arguments.word, way, arguments.account, fence=sandbox.fence)
        print(f"rosadelmar: {arguments.word} is signed in by {way}", flush=True)
        return 0
    last: list[str] = []

    def said(event: dict[str, object]) -> None:
        last[:] = [str(event["event"])]
        print(json.dumps(event), flush=True)

    def pasted() -> str | None:
        line = sys.stdin.readline()
        return None if line == "" else line.rstrip("\r\n")

    harnesses.sign_in_headless(
        arguments.word,
        way,
        arguments.account,
        emit=said,
        read_input=pasted,
        fence=sandbox.fence,
    )
    return 0 if last == ["signed_in"] else 1


def _account(arguments: argparse.Namespace) -> int:
    """An account of an added harness: added beside its person's own login, in the folder they
    name or Durin's, signed in there by one of its ways where they name one, and started as its
    agents are; or removed, its folder kept."""
    word, name = arguments.word, arguments.account
    if arguments.act == "remove":
        gone = harnesses.remove_account(word, name)
        print(f"rosadelmar: {word}/{name} is removed; its login stays in {gone.folder}", flush=True)
        return 0
    if arguments.act != "add":
        raise ValueError("--account goes with add WORD or remove WORD")
    if arguments.command or arguments.login or arguments.yes:
        raise ValueError("an account is its harness's: add the harness first, then its account")
    account = harnesses.add_account(word, name, arguments.folder)
    if arguments.sign_in is not None:
        harnesses.sign_in(word, arguments.sign_in, name, fence=sandbox.fence)
    harness = harnesses.named_by(word)
    assert harness is not None
    said = sandbox.checked(harness, name)
    print(
        f"rosadelmar: {word}/{name} is added, its login in {account.folder}\n"
        f"{doctor.stood(harness, said, name)}",
        flush=True,
    )
    return 0 if said.why is None else doctor.UNRUNNABLE


def status(arguments: argparse.Namespace) -> int:
    """The doctor's reading, the service's, and the host's last memory reading where it wrote
    one, and the doctor's code."""
    report = doctor.check(pair.KEY.expanduser(), True)
    more: dict[str, object] = {"service": service.status()}
    if (reading := host.memory(service.served().expanduser() / host.SERVING)) is not None:
        more["resources"] = reading
    _said(report, arguments.json, **more)
    return report.code


def sandboxed(arguments: argparse.Namespace) -> int:
    """This computer's sandbox turned on or off, then where each harness's agents run here."""
    if arguments.switch is not None:
        sandbox.turn(arguments.switch == "on")
        print(
            f"rosadelmar: this computer's sandbox: {arguments.switch}, from each agent's next turn"
        )
    for each in harnesses.added():
        said = sandbox.said(each)
        # What takes a line to paste is no place they run in.
        print(f"{each.word}: {said}" if "\n" in said else f"{each.word}: its agents run {said}")
    return 0


def updated(arguments: argparse.Namespace) -> int:
    """The host's own updates turned on or off; else the newer release this computer takes laid,
    for its running host to try once no lab is mid-turn, or, with ``--now`` or where its service is
    not running, on trial at once, its service started again to try it; where no service serves
    through the releases, as on a computer whose service was never turned on, used at once."""
    key = pair.KEY.expanduser()
    if arguments.switch is not None:
        update.turn(key, arguments.switch == "on")
        print(f"rosadelmar: this computer's service updates itself: {arguments.switch}")
        return 0
    document = site.read(path=key.parent / site.KEPT.name).document
    if not key.is_file():
        print(
            "rosadelmar update: this computer keeps no key, which names the release it takes: "
            "`rosadelmar computer setup` pairs it",
            file=sys.stderr,
        )
        return 1
    if not release.laid():
        print(
            "rosadelmar update: this rosadelmar is not one of the releases under "
            f"{release.ROOT}: install by the one line ({document.site}/computer)",
            file=sys.stderr,
        )
        return 1
    entry, said = update.offered(document.relay, key.read_text().strip(), release.ROOT, again=True)
    if entry is None:
        # Not every reason is the computer's to mend, and one is no fault at all (it is the newest):
        # where the doctor says it is too old for the relay, the website's line reinstalls the
        # newest, whatever key signed it, and keeps this computer's key.
        print(
            f"rosadelmar update: {said}. Where `rosadelmar computer doctor` says this rosadelmar "
            "is older than the relay serves (11), reinstall the newest by the website's line, "
            f"which keeps this computer's key: `{site.reinstall(document.site)}`",
            file=sys.stderr,
        )
        return 1
    update.lay(entry, release.ROOT)
    # Tried again, as its person asks by hand: one set aside is no more.
    (release.ROOT / release.ASIDE / entry["version"]).unlink(missing_ok=True)
    if not service.launched() or not service.status()["on"]:
        # No service serves here, so nothing is cut and nothing tries it: it is kept at once.
        release.keep(entry["version"])
        print(f"rosadelmar: {said} is laid and in use: no service serves here, so none was cut")
        return 0
    # A host the floor ended holds nothing as it waits for its service to start it again, and says
    # so (`host.floored`): it is as one not running, and the release is tried at once, cutting
    # nothing. One the floor rose over that still serves holds its turns, as any running host does.
    running = service.status()["active"] and not host.floored(service.served().expanduser())
    if running and not arguments.now:
        if update.off(key):
            print(
                f"rosadelmar: {said} is laid, but this computer's service updates itself: off, so "
                "it does not try it: `rosadelmar update on` lets it, once no agent is mid-turn, or "
                "`rosadelmar update --now` tries it now"
            )
            return 0
        print(
            f"rosadelmar: {said} is laid: this computer's service starts no new turn for up to "
            f"{update.HOLD_SECONDS / 60:g} minutes and tries it once no agent is mid-turn, keeping "
            "it once it has connected and its doctor gets as far as before (`rosadelmar update "
            "--now` tries it now, cutting the turns under way)"
        )
        return 0
    mid = host.turning(service.served().expanduser() / host.SERVING) if running else 0
    if mid:
        print(f"rosadelmar update: {mid} agent(s) mid-turn here, each told its turn was cut")
    if (reach := doctor.measured(key)) is None:
        print(
            "rosadelmar update: the doctor could not read this computer now (the relay out of "
            "reach, or its own failure above): try again later",
            file=sys.stderr,
        )
        return 1
    release.begin(entry["version"], reach, release.ROOT)
    service.again()
    print(
        f"rosadelmar: {said} is laid and on trial: the service serves it now and keeps it once "
        "it has connected and its doctor gets as far as before"
    )
    return 0


def notice() -> str | None:
    """Once a day, where this is a release and no service serves here to update itself, nor has its
    person turned updates off: the newer release the relay names to this computer's key, in one
    line that says ``rosadelmar update`` lays it; else None. It asks only once a day whatever the
    answer, and a relay out of reach, or one that refuses the key, is asked again the next day."""
    key, asked = pair.KEY.expanduser(), release.ROOT / ASKED
    if not release.laid() or not key.is_file() or update.off(key):
        return None
    try:
        if time.time() - asked.stat().st_mtime < NOTICE_SECONDS:
            return None
    except FileNotFoundError:
        pass
    if service.launched() and service.status()["on"]:
        return None
    asked.touch()
    document = site.read(path=key.parent / site.KEPT.name).document
    try:
        entry, said = update.offered(document.relay, key.read_text().strip(), release.ROOT)
    except (Unpaired, OSError, ValueError):
        # A key the relay refuses, or a relay out of reach, is the doctor's to say, not this line's.
        return None
    if entry is None:
        return None
    return f"{said} is out: `rosadelmar update` lays it (`rosadelmar update off` stops this line)"


def _said(report: doctor.Report, as_json: bool, **more) -> None:
    if as_json:
        print(json.dumps({**report.as_json(), **more}), flush=True)
        return
    doctor.printed(report)
    for name, value in more.items():
        print(f"{name}: {json.dumps(value)}")


def main(argv: list[str] | None = None, prog: str = "durin") -> None:
    """The command, as ``prog`` names it: ``durin``, or ``rosadelmar computer`` for the command
    that holds it (``durin.cli``)."""
    given = sys.argv[1:] if argv is None else argv
    if given[:1] and given[0] in VERBS:
        VERBS[given[0]](given[1:])
        return
    parser = argparse.ArgumentParser(
        prog=prog, description="One command for a computer that serves its runs' agents."
    )
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="VERB")
    made = verbs.add_parser("setup", help="pair this computer, serve, and wait for the doctor")
    made.add_argument(
        "--name",
        default=socket.gethostname().split(".")[0],
        help="this computer's name, as its person sees it: its host name unless named",
    )
    made.add_argument(
        "--wait", type=float, default=120.0, help="how long to wait for the doctor, in seconds"
    )
    made.add_argument(
        "--code",
        help="the setup code the website's line carries, which pairs with no approval",
    )
    made.add_argument("--json", action="store_true", help="JSON lines for an agent")
    made.set_defaults(folders=(service.ROOT, service.CACHE))
    stands = verbs.add_parser("status", help="where this computer stands")
    stands.add_argument("--json", action="store_true", help="one JSON object, for an agent")
    updating = verbs.add_parser(
        "update",
        help="lay the newer release, for the host to try once no agent is mid-turn, or turn the "
        "host's own updates on|off",
        description="Lay the newer release this computer takes, for its host to try once no agent "
        "is mid-turn, starting no new turn meanwhile; or at once with --now, or where its service "
        "is stopped. on|off turns the host's own updates on or off.",
    )
    updating.add_argument("switch", nargs="?", choices=["on", "off"])
    updating.add_argument(
        "--now",
        action="store_true",
        help="try it now, cutting every turn under way, whose agent is told so",
    )
    updating.set_defaults(json=False)
    fencing = verbs.add_parser(
        "sandbox",
        help="where your agents run here, in the sandbox or not, or turn it on|off",
        description="Where your agents run here: in the sandbox, which lets an agent and its work "
        "read nothing of your home but its run's folders, its harness and its login, or outside "
        f"it. on|off turns the sandbox on or off. To let them read a folder more, put it on a line "
        f"of {pair.KEY.parent / sandbox.READS}.",
    )
    fencing.add_argument("switch", nargs="?", choices=["on", "off"])
    fencing.set_defaults(json=False)
    has = verbs.add_parser(
        "harness",
        help="list agents, add one interactively or by name, or remove one",
        description="The programs your agents run on here, each one that speaks the Agent Client "
        "Protocol (ACP). With nothing: each as it stands, with its models. In a terminal, `add` "
        "lets you choose an installed agent, a registry entry or your own command. In a script, "
        "give a name. `add claude` fetches "
        "one from ACP's registry; `add hermes -- hermes acp` adds one installed here already, by "
        "its own command; adding one again renews it, by its own command where it was added by "
        "one. `add codex --account work --sign-in WAY` adds another account of an added harness, "
        "signed in in a folder of its own, which its agents go on on as another's plan's limit is "
        "reached; `remove codex --account work` removes it. `sign-in codex WAY --headless` signs "
        "an added one in with no screen here, each step a JSON line.",
    )
    has.add_argument("act", nargs="?", choices=["add", "remove", "sign-in"])
    has.add_argument("word", nargs="?", help="its word: claude, codex, cursor, opencode, any other")
    has.add_argument(
        "--yes", action="store_true", help="add one that is new to rosadelmar, as it says"
    )
    has.add_argument("--sign-in", metavar="WAY", help="sign it in first, by one of its own ways")
    has.add_argument(
        "--login",
        action="append",
        metavar="PATH",
        help="where its login is in your home, a file or a folder ending in /, each once: its "
        "agents then run in the sandbox, on a copy of each file",
    )
    has.add_argument(
        "--account",
        metavar="NAME",
        help="an account of the harness WORD beside your own login, its own setup: add or "
        "remove it",
    )
    has.add_argument(
        "--folder",
        metavar="DIR",
        help="with --account, the folder of your home its login is in, laid out as your home is "
        "(Durin's own unless given)",
    )
    has.add_argument("--json", action="store_true", help="JSON lines for an agent")
    has.add_argument(
        "--headless",
        action="store_true",
        help="with sign-in WORD WAY: no browser opens here; each link, device code, prompt and "
        "line it prints is a JSON line on stdout, and each line of stdin goes to its own command",
    )
    # Its own command after `--`, whose options are its own; an option of ours after its word, ours.
    has.add_argument("command", nargs="*", help="-- its own command")
    for name in VERBS:
        verbs.add_parser(name, help=f"durin {name} --help says")
    arguments = parser.parse_args(given)
    if (
        arguments.verb == "harness"
        and arguments.act
        and not arguments.word
        and not (given == ["harness", "add"] and sys.stdin.isatty())
    ):
        parser.error("give an agent name, for example claude or codex")
    run = {
        "setup": setup,
        "status": status,
        "update": updated,
        "harness": harness,
        "sandbox": sandboxed,
    }[arguments.verb]
    try:
        code = run(arguments)
    except (pair.Ended, Unpaired, OSError, ValueError, subprocess.CalledProcessError) as error:
        why = getattr(error, "stderr", None) or str(error)
        if arguments.verb == "setup":
            # What it did stays done (a code once redeemed is spent), so setup again goes on.
            why = f"{why}; what setup did stays done, so `{prog} setup` run again goes on from it"
        if getattr(arguments, "headless", False):
            # A headless sign-in's every line is one of its events.
            print(json.dumps({"event": "error", "why": why}), flush=True)
            sys.exit(1)
        if arguments.json:
            print(json.dumps({"event": "failed", "error": why}), flush=True)
            sys.exit(1)
        sys.exit(f"{prog} {arguments.verb}: {why}")
    sys.exit(code)


__all__ = [
    "harness",
    "main",
    "notice",
    "paired",
    "sandboxed",
    "setup",
    "signed_in",
    "status",
    "updated",
]


if __name__ == "__main__":
    main()
