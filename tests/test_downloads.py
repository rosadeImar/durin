"""What agents' commands download is counted for the computer's day and stops at its cap
(`durin.session.downloads`)."""

import asyncio
import contextlib
import http.client
import os
import subprocess
from types import SimpleNamespace

import pytest

from durin.session import downloads, jobs, session_program

BODY = b"x" * 1000


@pytest.fixture(autouse=True)
def direct(monkeypatch):
    monkeypatch.setattr(downloads, "getproxies", dict)


@contextlib.asynccontextmanager
async def _computer(path):
    """The computer's proxy, and a server outside that keeps what it is asked, each until closed."""
    asked = []

    async def answer(reader, writer):
        asked.append((await reader.readuntil(b"\r\n\r\n")).decode())
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(BODY), BODY))
        writer.close()

    outside = await asyncio.start_server(answer, "127.0.0.1", 0)
    serving = asyncio.create_task(downloads.serve(path))
    while downloads.address is None:
        await asyncio.sleep(0)
    try:
        yield outside.sockets[0].getsockname()[1], asked
    finally:
        serving.cancel()
        outside.close()
        await asyncio.wait([serving])


async def _get(port, tunnel=False):
    def get():
        connection = http.client.HTTPConnection(*downloads.address, timeout=10)
        if tunnel:
            connection.set_tunnel("127.0.0.1", port)
        connection.request("GET", "/a?b" if tunnel else f"http://127.0.0.1:{port}/a?b")
        return connection.getresponse().read()

    return await asyncio.to_thread(get)


def test_a_day_of_downloads_ends_at_the_cap_whatever_restarts_and_the_next_begins(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(downloads, "DAY_BYTES", 3 * len(BODY))
    monkeypatch.setattr(downloads, "STEP_BYTES", 1)
    today = SimpleNamespace(today=lambda: SimpleNamespace(isoformat=lambda: day))
    monkeypatch.setattr(downloads, "date", today)
    day = "2026-12-27"

    async def run():
        nonlocal day
        async with _computer(tmp_path / "count") as (port, asked):
            assert await _get(port) == await _get(port, tunnel=True) == BODY
            assert [each.split("\r\n")[0] for each in asked] == ["GET /a?b HTTP/1.1"] * 2
        async with _computer(tmp_path / "count") as (port, asked):
            with pytest.raises(http.client.HTTPException):
                await _get(port)  # cut as the cap is met
            assert (await _get(port)).decode().strip() == downloads.FULL
            with pytest.raises(OSError, match=downloads.FULL):
                await _get(port, tunnel=True)
            assert len(asked) == 1
            day = "2026-12-28"
            assert await _get(port) == BODY

    asyncio.run(run())


def test_a_download_goes_on_through_its_persons_own_proxy(tmp_path, monkeypatch):
    async def run():
        async with _computer(tmp_path / "count") as (port, asked):
            theirs = f"http://me:p%40ss@127.0.0.1:{port}"
            monkeypatch.setattr(downloads, "getproxies", lambda: {"http": theirs, "https": theirs})
            monkeypatch.setattr(downloads, "proxy_bypass", lambda host: False)
            await _get(9)
            with contextlib.suppress(OSError, http.client.HTTPException):
                await _get(9, tunnel=True)
        plain, tunnel = asked
        assert plain.startswith("GET http://127.0.0.1:9/a?b HTTP/1.1\r\n")
        assert tunnel.startswith("CONNECT 127.0.0.1:9 HTTP/1.1\r\n")
        assert all("Proxy-Authorization: Basic bWU6cEBzcw==\r\n" in each for each in asked)

    asyncio.run(run())


def test_an_agents_commands_are_given_the_proxy_and_its_harness_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(downloads, "address", ("127.0.0.1", 1234))
    lab = session_program.Lab(session_program.Network.of("off"), (), {}, 100, 2**30, walled=False)
    environment = session_program.shell(lab, tmp_path)
    assert "https_proxy" not in environment
    session_program.profile(lab, tmp_path)
    said = subprocess.run(
        ["bash", "-lc", "echo $https_proxy"], env=environment, capture_output=True, text=True
    )
    assert said.stdout == "http://127.0.0.1:1234\n"
    session = SimpleNamespace(directory=tmp_path, lab=lab)
    job = jobs.Runs(session, tmp_path, None, None).environment
    assert job == {
        "PATH": os.environ["PATH"],
        **session_program.proxy_environment(("127.0.0.1", 1234)),
    }
