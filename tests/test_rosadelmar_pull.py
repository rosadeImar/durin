"""A pull writes the source byte for byte and tells the caller only what it wrote."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from durin import cli

DETAIL = "request grade-7, program abcdef"
ASK = {"verb": "program.source", "on": "trial"}


def answer(raw="", detail=DETAIL, **line):
    return json.dumps({"state": "done", "detail": detail, **line}) + ("\n" + raw if raw else "")


def test_the_release_launcher_reports_a_refusal_without_a_traceback(tmp_path):
    done = subprocess.run(
        [sys.executable, "-I", "-m", "durin.cli", "pull", "trial"],
        env={"HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 2 and not done.stdout
    assert "rosadelmar login" in done.stderr and "Traceback" not in done.stderr


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A paired site's sequence of replies, recording each ask and text read."""
    monkeypatch.chdir(tmp_path)

    def replies(*answers):
        calls, left = [], iter(answers)

        def call(tool, given):
            name = tool["name"]
            if name == "ask":
                given = {key: value for key, value in given.items() if key != "id"}
            calls.append((name, given))
            reply = next(left)
            return reply if isinstance(reply, tuple) else (reply, False)

        monkeypatch.setattr(cli, "call", call)
        return calls

    return replies


def test_v2_frames_are_utf8_byte_lengths_with_no_newline_or_marker_restrictions(
    site, capsys, tmp_path
):
    saved = {
        "program.py": "return_value = '🍎'",
        "docs/notes for me.md": "Hello\r\n#%file 3 not-a-file\nabc\n",
        "empty": "",
    }
    raw = "#%tree v2\n" + "".join(
        f"#%file {len(body.encode())} {name}\n{body}\n" for name, body in saved.items()
    )
    calls = site(answer(raw))
    assert cli.main(["pull", "trial"]) == 0
    assert calls == [("ask", ASK)]
    assert (
        capsys.readouterr().out
        == json.dumps(
            {
                "run": "trial",
                "request": "grade-7",
                "program": "abcdef",
                "into": "program",
                "files": sorted(saved),
                "bytes": sum(len(source.encode()) for source in saved.values()),
            },
            separators=(",", ":"),
        )
        + "\n"
    )
    for name, body in saved.items():
        assert (tmp_path / "program" / name).read_bytes() == body.encode()


def test_v1_recovers_omitted_source_and_skips_the_files_supplied_by_the_task(site, tmp_path):
    detail = (
        DETAIL + ", leaving out CARD.md (the task's card), score.py (the run's measure), "
        "tail.py (no final newline), blob (not UTF-8)"
    )
    calls = site(
        answer(json.dumps("#%tree v1\n#%file a.py\na\n\n#%file lib/b.py\nb\n"), detail),
        answer(json.dumps("tail")),
    )
    assert cli.main(["pull", "trial", "--request", "grade-7", "--into", "copy"]) == 0
    assert calls == [
        ("ask", {**ASK, "params": {"request": "grade-7"}}),
        ("ask", {**ASK, "params": {"request": "grade-7", "path": "tail.py"}}),
    ]
    assert (tmp_path / "copy/a.py").read_bytes() == b"a\n\n"
    assert (tmp_path / "copy/lib/b.py").read_bytes() == b"b\n"
    assert (tmp_path / "copy/tail.py").read_bytes() == b"tail"


def test_a_listing_pins_the_grade_and_reads_a_large_file_from_the_teams_log(site, tmp_path, capsys):
    listing = {"program": "hash", "files": [{"path": "go.py"}, {"path": "notes"}]}
    calls = site(
        answer(json.dumps(listing)),
        answer('"""A docstring."""\npass\n'),
        answer(text=[23, 100000]),
        'éa\n{"cut":true,"after":3}',
        'long\n{"cut":true,"after":7}',
        "er",
    )
    assert cli.main(["pull", "trial"]) == 0
    assert calls == [
        ("ask", ASK),
        ("ask", {**ASK, "params": {"request": "grade-7", "path": "go.py"}}),
        ("ask", {**ASK, "params": {"request": "grade-7", "path": "notes"}}),
        ("text", {"at": 23, "size": 100000}),
        ("text", {"at": 23, "size": 100000, "after": 3}),
        ("text", {"at": 23, "size": 100000, "after": 7}),
    ]
    assert (tmp_path / "program/notes").read_bytes() == "éa\nlonger".encode()
    assert (tmp_path / "program/go.py").read_bytes() == b'"""A docstring."""\npass\n'
    assert json.loads(capsys.readouterr().out)["program"] == "hash"


def test_an_older_site_requires_a_log_and_quotes_its_single_file(site, tmp_path):
    calls = site(
        answer(detail=DETAIL + ", its file src/answer.py", text=[17, 50]),
        ("log is required", True),
        json.dumps("def main(): pass\n"),
    )
    assert cli.main(["pull", "trial"]) == 0
    assert calls[1:] == [
        ("text", {"at": 17, "size": 50}),
        ("text", {"log": "yours", "at": 17, "size": 50}),
    ]
    assert (tmp_path / "program/src/answer.py").read_bytes() == b"def main(): pass\n"


@pytest.mark.parametrize("path", ["../escape", "/absolute", "sub/../escape", "a//b", "link/file"])
def test_an_unsafe_path_refuses_the_whole_tree_before_any_write(site, tmp_path, path):
    into = tmp_path / "program"
    into.mkdir()
    (into / "link").symlink_to(tmp_path, target_is_directory=True)
    site(answer(f"#%tree v1\n#%file safe\none\n#%file {path}\ntwo\n"))
    with pytest.raises(cli.Refused, match="unsafe"):
        cli.main(["pull", "trial"])
    assert not (into / "safe").exists()


def test_a_live_runs_source_row_reads_its_pointer_from_the_runs_log(site, tmp_path, capsys):
    calls = site(
        answer(
            detail="source is document 1 of job-9: the run's log answers it",
            source={"kind": "source", "request": "grade-9", "program": "livehash", "text": [8, 40]},
        ),
        "x = 9\n",
    )
    assert cli.main(["pull", "trial"]) == 0
    assert calls == [("ask", ASK), ("text", {"run": "trial", "at": 8, "size": 40})]
    assert (tmp_path / "program/program.py").read_bytes() == b"x = 9\n"
    assert json.loads(capsys.readouterr().out)["program"] == "livehash"


def test_a_short_v2_file_and_an_unsettled_request_do_not_write_source(site, tmp_path):
    site(answer("#%tree v2\n#%file 8 program.py\nshort\n"))
    with pytest.raises(cli.Refused, match="boundary"):
        cli.main(["pull", "trial"])
    site(json.dumps({"state": "waiting", "read": "read again"}))
    with pytest.raises(cli.Refused, match="read again"):
        cli.main(["pull", "trial"])
    assert not (tmp_path / "program").exists()
