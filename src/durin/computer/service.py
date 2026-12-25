"""Serving as a service of the person's, not a process of a terminal.

Serving is no background process of the agent that set it up, whose labs would end with that agent's
session: it is the person's own service, started at their login, which runs this durin's
``durin.computer.host`` with the arguments its ``on`` was given and is started again ten seconds
after it ends, but for the one end that asks the person for something: a refused key
(``UNPAIRED``), which pairs again. An outdated durin (``OUTDATED``) ends an hour after the floor
ended it (``host.FLOOR_SECONDS``) and is started again too, to read the floor and try its update
again. A durin laid among the
releases (``durin.rosadelmar.release.laid``) serves through their launcher (``program``), which
serves a version on trial once, so that it updates itself (``durin.rosadelmar.update``).

- On Linux, a systemd user unit, ``durin.service``, kept while they are logged out where they
  allow it (lingering), its arguments kept in ``~/.config/durin/host.env``. What it runs, its
  agents and all they start, holds at most ``MEMORY`` of the computer's memory together, and what is
  killed at that ends alone, the service and its agents going on: an agent's commands and jobs are
  killed before it (``durin.session.isolation.FIRST``). It is at most ``TASKS`` processes and
  threads, past which none of it starts another. An update's first start writes the unit as
  it is now (``serve``).
- On a Mac, a LaunchAgent, ``com.rosadelmar.durin`` in ``~/Library/LaunchAgents``, its
  arguments in its file, which launchd starts again after any end in error: so it runs the
  package's ``durin service serve``, which ends with 0 at the host's end that asks the
  person (``agent``, ``serve``). It logs to ``~/Library/Logs``. macOS says so in a notification,
  Background Items Added, and lists it in its Login Items by its program's name, ``durin``.

Run as ``durin service on [--root ROOT] [--cache CACHE] [--token-file KEY]``, its folders
``ROOT`` and ``CACHE`` unless named, ``durin service off`` and ``durin service status``
(JSON: ``{"on", "active", "launched"}``). Its agents run on the harnesses its person added
(``durin.harness.harnesses``).
"""

from __future__ import annotations

import argparse
import os
import plistlib
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from durin import _json as json
from durin.computer import host
from durin.rosadelmar import release
from durin.rosadelmar.pair import KEY

UNIT = "durin.service"
UNITS = Path("~/.config/systemd/user")
ENVIRONMENT = Path("~/.config/durin/host.env")
LABEL = "com.rosadelmar.durin"
AGENT = Path(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG = Path("~/Library/Logs/durin.log")
# Where a computer serves from unless its person names other folders: its runs' sessions, and the
# cache of what it fetches.
ROOT = Path("~/durin/runs")
CACHE = Path("~/durin/cache")
# What a Mac's agent finds its programs on, which launchd gives none of the person's: those its
# person installed, Homebrew's and /usr/local's, before the system's, as a lab's shell has them.
_MAC_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MAC = sys.platform == "darwin"
# The most of the computer's memory that what a Linux service runs holds, the rest its person's.
MEMORY = "80%"
# The most processes and threads it is at once, so that none it runs takes all its person's system
# has.
TASKS = 16384
# What `launchctl bootstrap` ended with when the service was turned on from an agent's sandboxed
# shell, where a terminal's worked.
_SANDBOXED = 5
# How long launchd may take to let a running service go once `launchctl bootout` has returned: until
# its process ends, which launchd waits for 20 seconds (its ExitTimeOut) before it kills it. A
# `bootstrap` before then ends 5 too, so that setup run again failed every other time.
_GONE_SECONDS = 25


def program() -> list[str]:
    """What serves: the releases' launcher where this durin is one of them, else this
    durin's host, on a Mac by its package's ``durin`` (``launcher``)."""
    if release.laid():
        return [str(release.ROOT / release.LAUNCHER)]
    return (
        [str(launcher()), "service", "serve"]
        if MAC
        else [sys.executable, "-m", "durin.computer.host"]
    )


def launched() -> bool:
    """Whether the service, as it is written, serves through the releases' launcher, which serves a
    version on trial at its next start."""
    start = str(release.ROOT / release.LAUNCHER)
    try:
        if MAC:
            return plistlib.loads(AGENT.expanduser().read_bytes())["ProgramArguments"][0] == start
        return f"ExecStart={start} " in (UNITS.expanduser() / UNIT).read_text()
    except (OSError, ValueError, KeyError, IndexError):
        return False


def unit(start: list[str]) -> str:
    """The unit's text: ``start`` (``program``), with the arguments ``host.env`` keeps."""
    return f"""[Unit]
Description=durin: serve this computer's runs
Wants=network-online.target
After=network-online.target

[Service]
EnvironmentFile=%h/.config/durin/host.env
ExecStart={" ".join(start)} $DURIN_ARGUMENTS
Restart=on-failure
RestartSec=10
RestartPreventExitStatus={host.UNPAIRED}
MemoryMax={MEMORY}
TasksMax={TASKS}
OOMPolicy=continue

[Install]
WantedBy=default.target
"""


def arguments(root: Path, cache: Path, key: Path = KEY) -> list[str]:
    """``durin.computer.host``'s arguments for the service: its root, key and cache."""
    return [str(root), "--token-file", str(key), "--cache", str(cache)]


def _written() -> list[str]:
    """The arguments the service as written serves with, none where it is not written."""
    try:
        if MAC:
            return plistlib.loads(AGENT.expanduser().read_bytes())["ProgramArguments"]
        return shlex.split(ENVIRONMENT.expanduser().read_text().strip().partition("=")[2])
    except (FileNotFoundError, KeyError, ValueError):
        return []


def served() -> Path:
    """The root the service as written serves its runs' sessions from, the one before its key
    (``arguments``), else ``ROOT``."""
    argv = _written()
    return Path(argv[argv.index("--token-file") - 1]) if "--token-file" in argv[1:] else ROOT


def launcher(python: str = sys.executable) -> Path:
    """The package's ``durin`` beside this durin's interpreter (``python/bin/``), which a
    Mac's agent runs, so that macOS names its item in Login Items ``durin``, not ``sh``."""
    return Path(python).resolve().parents[2] / "bin" / "durin"


def agent(argv: list[str], start: list[str]) -> dict[str, Any]:
    """A Mac's LaunchAgent: ``start`` (``program``), which serves with ``argv`` through ``durin
    service serve`` (``serve``), so that launchd starts it again only after an end in error; and
    Standard, not Background, which launchd would slow."""
    return {
        "Label": LABEL,
        "ProgramArguments": [*start, *argv],
        "EnvironmentVariables": {"PATH": _MAC_PATH},
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "ProcessType": "Standard",
        "StandardOutPath": str(LOG.expanduser()),
        "StandardErrorPath": str(LOG.expanduser()),
    }


def serve(argv: list[str]) -> None:
    """The host with ``argv``, as a Mac's agent and the releases' launcher run it: ending 0 where it
    ended asking its person for something (a refused key), since launchd
    starts an agent again after any end in error and cannot be told which. The unit the launcher
    runs it in, where an older durin wrote it, is first written as this one writes it, and
    holds from then on."""
    unit_file = UNITS.expanduser() / UNIT
    if not MAC and launched() and unit_file.read_text() != (text := unit(program())):
        unit_file.write_text(text)
        _systemctl("daemon-reload", check=False)
        # A reload holds a running unit to no limit it did not start with.
        limits = (f"MemoryMax={MEMORY}", f"TasksMax={TASKS}")
        _systemctl("set-property", "--runtime", UNIT, *limits, check=False)
    try:
        host.main(argv)
    except SystemExit as end:
        if end.code == host.UNPAIRED:
            sys.exit(0)
        raise


def _launchctl(*words: str) -> int:
    return subprocess.run(["/bin/launchctl", *words], capture_output=True).returncode


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _gone() -> None:
    """Once launchd holds no service of ours, or ``_GONE_SECONDS`` have passed."""
    deadline = time.monotonic() + _GONE_SECONDS
    while _launchctl("print", f"{_domain()}/{LABEL}") == 0 and time.monotonic() < deadline:
        time.sleep(0.1)


def _systemctl(*words: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["systemctl", "--user", *words], check=check, capture_output=True, text=True
    )


def on(argv: list[str]) -> None:
    """The service written with ``argv`` as the host's, and started, again where it ran: on a Mac
    its agent, loaded; on Linux its unit, enabled, and lingering asked for with no password prompt,
    so that it serves while its person is logged out, where they may. The durin that wrote it
    is the one that serves."""
    start = program()
    if MAC:
        if not Path(start[0]).is_file():
            raise OSError(f"serve from durin's package: no durin at {start[0]}")
        path = AGENT.expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        LOG.expanduser().parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps(agent(argv, start)))
        _launchctl("bootout", f"{_domain()}/{LABEL}")
        _gone()
        if (code := _launchctl("bootstrap", _domain(), str(path))) != 0:
            # A file launchd did not take would read as on.
            path.unlink()
            if code == _SANDBOXED:
                raise OSError(
                    f"launchctl bootstrap ended {code}, as it does when the service is turned on "
                    "from an agent's sandboxed shell: run `rosadelmar computer setup` in a "
                    "terminal of yours"
                )
            raise OSError(f"launchctl bootstrap ended {code}")
        return
    units = UNITS.expanduser()
    units.mkdir(parents=True, exist_ok=True)
    (units / UNIT).write_text(unit(start))
    environment = ENVIRONMENT.expanduser()
    environment.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    environment.write_text(f"DURIN_ARGUMENTS={shlex.join(argv)}\n")
    _systemctl("daemon-reload")
    _systemctl("enable", UNIT)
    # Started again where it runs, so that the durin that wrote it is the one that serves.
    _systemctl("restart", UNIT)
    subprocess.run(
        ["loginctl", "--no-ask-password", "enable-linger"], check=False, capture_output=True
    )


def off() -> None:
    """The service stopped and its agent or unit gone, so that nothing is left to start it."""
    if MAC:
        _launchctl("bootout", f"{_domain()}/{LABEL}")
        AGENT.expanduser().unlink(missing_ok=True)
        return
    _systemctl("disable", "--now", UNIT, check=False)
    (UNITS.expanduser() / UNIT).unlink(missing_ok=True)
    _systemctl("daemon-reload", check=False)


def status() -> dict[str, Any]:
    """Whether the service is on (``on``: its agent's file, its unit enabled), running
    (``active``), and serving through the releases' launcher (``launched``), which a service a
    checkout wrote does not, so that whoever installed a release beside it knows to turn it on
    again."""
    if MAC:
        on = AGENT.expanduser().is_file()
        if not on:
            return {"on": False, "active": False, "launched": False}
        said = subprocess.run(
            ["/bin/launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True, text=True
        )
        running = said.returncode == 0 and "state = running" in said.stdout
        return {"on": True, "active": running, "launched": launched()}
    try:
        enabled = _systemctl("is-enabled", UNIT, check=False).stdout.strip() == "enabled"
        active = _systemctl("is-active", UNIT, check=False).stdout.strip() == "active"
    except OSError:
        return {"on": False, "active": False, "launched": False}
    return {"on": enabled, "active": active, "launched": launched()}


def again() -> None:
    """The service started again where it is on: after a new pairing, which a refused key's end
    (``UNPAIRED``, which the service does not restart on) waits for. Nothing where it is not on."""
    if MAC:
        if AGENT.expanduser().is_file():
            _launchctl("kickstart", "-k", f"{_domain()}/{LABEL}")
        return
    try:
        if status()["on"]:
            _systemctl("restart", UNIT, check=False)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> None:
    given = sys.argv[1:] if argv is None else argv
    if given[:1] == ["serve"]:
        serve(given[1:])
        return
    parser = argparse.ArgumentParser(prog="durin service", description=__doc__.split("\n")[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    start = verbs.add_parser("on", help="serve as a service of yours, from now and at each login")
    start.add_argument("--root", type=Path, default=ROOT, help=f"{ROOT} unless named")
    start.add_argument("--cache", type=Path, default=CACHE, help=f"{CACHE} unless named")
    start.add_argument("--token-file", type=Path, default=KEY)
    verbs.add_parser("off", help="serve no more")
    verbs.add_parser("status", help="whether it serves (JSON)")
    said = parser.parse_args(argv)
    try:
        if said.verb == "on":
            on(
                arguments(
                    said.root.expanduser().resolve(),
                    said.cache.expanduser().resolve(),
                    said.token_file.expanduser().resolve(),
                )
            )
        elif said.verb == "off":
            off()
        print(json.dumps(status()))
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"durin service: {getattr(error, 'stderr', None) or error}")


__all__ = [
    "AGENT",
    "CACHE",
    "ENVIRONMENT",
    "LABEL",
    "UNIT",
    "agent",
    "again",
    "arguments",
    "launched",
    "launcher",
    "main",
    "off",
    "on",
    "program",
    "ROOT",
    "serve",
    "status",
    "unit",
]


if __name__ == "__main__":
    main()
