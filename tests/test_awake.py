"""A person's computer kept awake while its host holds a session (``durin.computer.awake``), which a
run's labs there rely on, since the run's clock and its machine dollars run on while the computer
sleeps: the host holds its system's inhibitor while it holds a session, one for all of them, and
lets it go once it holds none; and on Linux, where logind refuses its sleep lock, it holds the idle
lock alone, and where it gives neither (or has no logind), none, saying why. The inhibitors are
stand-ins, which hold nothing."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from durin import _json as json
from durin.computer import awake, host

RUN = "47888468-419a-4e20-9d02-59054e5af484"
# systemd-inhibit's or caffeinate's stand-in: it writes its arguments and its process's id, refuses
# each argument STAND_IN_REFUSES names as logind refuses a lock, and runs its command as each does.
STAND_IN = r"""#!/bin/sh
printf '%s\n' "$*" >> "$STAND_IN_LOG"
for each; do
  case " $STAND_IN_REFUSES " in
    *" $each "*) echo "Failed to inhibit: Access denied" >&2; exit 1;;
  esac
done
echo $$ >> "$STAND_IN_PIDS"
while [ "${1#-}" != "$1" ]; do shift; done
exec "$@"
"""


@pytest.fixture
def inhibitors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Both systems' inhibitors as stand-ins, first on the PATH, on Linux unless a test says."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name in ("systemd-inhibit", "caffeinate"):
        (folder / name).write_text(STAND_IN)
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STAND_IN_LOG", str(tmp_path / "ran"))
    monkeypatch.setenv("STAND_IN_PIDS", str(tmp_path / "pids"))
    monkeypatch.setenv("STAND_IN_REFUSES", "")
    monkeypatch.setattr(awake, "MAC", False)
    return tmp_path


@pytest.mark.parametrize("boots", [True, False], ids=["a clock since boot", "none"])
def test_a_sessions_clock_runs_on_while_its_computer_sleeps(monkeypatch, boots):
    """A laptop's lid closed for an hour takes an hour of its session's clock, as it takes one of
    its run's, though ``time.monotonic`` stood still."""
    now = [1000.0]
    clocks = {"monotonic": lambda: 5.0, "time": lambda: 0.0 if boots else now[0]}
    if boots:
        clocks |= {"CLOCK_BOOTTIME": 7, "clock_gettime": lambda which: now[which - 7]}
    monkeypatch.setattr(host, "time", SimpleNamespace(**clocks))
    clock = host._Clock(5400.0)
    clock.check()
    now[0] += 3600
    assert clock.remaining == 1800.0
    now[0] += 3600
    with pytest.raises(TimeoutError):
        clock.check()


def _ran(folder: Path) -> list[str]:
    return (folder / "ran").read_text().splitlines() if (folder / "ran").exists() else []


def _living(folder: Path) -> list[int]:
    """The inhibitors that held and still run."""
    pids = (folder / "pids").read_text().split() if (folder / "pids").exists() else []
    living = []
    for pid in map(int, pids):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        living.append(pid)
    return living


@pytest.mark.parametrize(
    ("mac", "command", "held"),
    [
        (False, "--no-ask-password --what=idle:sleep --mode=block --who=durin", "sleeping"),
        (True, "-i /bin/sh -c", "sleeping while idle"),
    ],
)
def test_a_computer_is_kept_awake_while_its_host_holds_a_session_and_let_sleep_once_it_holds_none(
    inhibitors, monkeypatch, mac, command, held
):
    monkeypatch.setattr(awake, "MAC", mac)
    monkeypatch.setattr(host, "STANDING_SECONDS", 0.01)
    standing = host._Standing(inhibitors / host.SERVING)

    async def until(enough) -> None:
        async with asyncio.timeout(10):
            while not enough():
                await asyncio.sleep(0.01)

    def said() -> dict:
        return json.loads((inhibitors / host.SERVING).read_text())["awake"]

    async def scenario() -> None:
        keeping = asyncio.ensure_future(standing.keep())
        await until(lambda: (inhibitors / host.SERVING).exists())
        assert said() == {"held": None, "refused": None} and _ran(inhibitors) == []
        standing.told(RUN, "lab-1")("opening", None)
        await until(lambda: said()["held"] == held)
        # A second session is held under the same inhibitor, which outlasts the first.
        standing.told(RUN, "lab-2")("resting", None)
        standing.sessions[RUN].pop("lab-1")
        await asyncio.sleep(0.1)
        assert said()["held"] == held and len(_living(inhibitors)) == 1
        standing.sessions[RUN].pop("lab-2")
        await until(lambda: said()["held"] is None)
        assert _living(inhibitors) == []
        # A session opened again holds it again.
        standing.told(RUN, "lab-3")("opening", None)
        await until(lambda: said()["held"] == held)
        keeping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await keeping

    asyncio.run(scenario())
    ran = _ran(inhibitors)
    assert len(ran) == 2 and all(line.startswith(command) for line in ran)
    # The host let it go as it stopped serving.
    assert _living(inhibitors) == []


@pytest.mark.parametrize(
    ("refuses", "missing", "held", "refused"),
    [
        (
            "--what=idle:sleep",
            False,
            "going idle",
            "sleeping (Failed to inhibit: Access denied)",
        ),
        (
            "--what=idle:sleep --what=idle",
            False,
            None,
            "sleeping (Failed to inhibit: Access denied); "
            "going idle (Failed to inhibit: Access denied)",
        ),
        ("", True, None, "No such file or directory"),
    ],
)
def test_where_logind_refuses_its_sleep_lock_linux_holds_what_it_gives_and_says_why(
    inhibitors, monkeypatch, refuses, missing, held, refused
):
    """logind's polkit refuses a sleep lock to a process of a person not at the computer (a
    service while they are logged out, a host run over SSH) but gives anyone the idle lock; a
    computer with no logind gives neither."""
    monkeypatch.setenv("STAND_IN_REFUSES", refuses)
    if missing:
        monkeypatch.setenv("PATH", str(inhibitors / "nothing"))
    kept = awake.Awake()
    kept.want(True)
    assert kept.held == held and refused in (kept.refused or "")
    assert len(_living(inhibitors)) == (held is not None)
    kept.want(False)
    assert kept.held is None and _living(inhibitors) == []
    # A refused lock is asked for again only as the computer comes to hold a session again.
    asked = len(_ran(inhibitors))
    kept.want(False)
    assert len(_ran(inhibitors)) == asked
    kept.want(True)
    assert kept.held == held
    kept.want(False)


def _logind(folder, monkeypatch, suspend, types):
    """logind as its two commands say it: whether it can suspend, and each session's screen."""
    monkeypatch.setattr(awake, "MAC", False)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    cases = "".join(f"{n}) echo {kind};;\n" for n, kind in enumerate(types))
    listed = "".join(f"echo '{n} 1000 ada'\n" for n in range(len(types)))
    for name, said in (
        ("busctl", suspend),
        (
            "loginctl",
            f'case "$1" in list-sessions)\n{listed}:;;\n*) case "$4" in\n{cases}esac;;\nesac',
        ),
    ):
        (folder / name).write_text(f"#!/bin/sh\n{said}\n")
        (folder / name).chmod(0o755)


@pytest.mark.parametrize(
    ("suspend", "types", "held", "said"),
    [
        ("echo 's \"na\"'", ["wayland"], None, "this computer cannot sleep"),
        ("echo 's \"challenge\"'", ["unspecified", "tty"], "going idle", "has no desktop"),
        ("echo 's \"yes\"'", [], "going idle", "has no desktop"),
        ("exit 1", ["tty"], "going idle", "has no desktop"),
        ("echo 's \"yes\"'", ["tty", "wayland"], "going idle", None),
        ("echo 's \"challenge\"'", ["x11"], "going idle", None),
        ("echo 's \"yes\"'", ["tty"], None, None),
    ],
)
def test_a_computer_stays_awake_by_itself_where_it_cannot_sleep_or_has_no_desktop(
    tmp_path, monkeypatch, suspend, types, held, said
):
    """logind says `na` of a computer that cannot suspend. One with no desktop is suspended by
    logind's idle action alone, which the host's idle lock holds; with a desktop, or no lock, it may
    sleep."""
    _logind(tmp_path, monkeypatch, suspend, types)
    found = awake.wakeful(held)
    assert found is None if said is None else said in found


def test_a_computer_whose_logind_does_not_answer_may_sleep(tmp_path, monkeypatch):
    monkeypatch.setattr(awake, "MAC", False)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert awake.wakeful("going idle") is None


def test_a_mac_is_not_asked_by_logind_whether_it_can_sleep(tmp_path, monkeypatch):
    monkeypatch.setattr(awake, "MAC", True)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert awake.wakeful(None) is None
