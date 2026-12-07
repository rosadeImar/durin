# Contributing

Durin is written here, by pull requests, from 2.0.0. Each is welcome:

- **Issues.** Something Durin or the `rosadelmar` command did that you did not expect, something
  these pages leave unclear, or a harness you would like a run to use. The issue form asks what you
  ran, what you expected and what happened. Leave out any key or token.
- **Vulnerability reports,** privately, by this repository's Security tab: `SECURITY.md` says what
  we want to hear of.
- **Pull requests.** One change each, with the tests that prove it. The facts of a harness Durin
  does not know yet are one file, `src/durin/harness/facts/WORD.toml`, like the others there.

## The check

Every pull request runs `check` (`.github/workflows/check.yml`) and is merged only once it
passes: the lint, a build of the Linux tar, that tar laid by `install.sh` on a clean runner with
the clean-computer check (`release/clean_computer.py`), and the tests. With
[uv](https://docs.astral.sh/uv/) at the version `pyproject.toml` pins, the same on your computer:

    uv run ruff check
    uv run ruff format --check
    uv run pytest
    uv run --no-project python release/build.py --out dist

The clean-computer check lays and removes a release in your own home, so it is left to the
runner.

## A release

A release is one pull request that sets `durin.__version__` (`src/durin/__init__.py`) and adds its
entry to `CHANGELOG.md`, what changed for a person who runs it, and, once merged, the tag `vVERSION`
on its commit. `.github/workflows/release.yml` does the rest: on a clean runner of each platform it
lays each tar by the one line and runs the clean-computer check, and on Linux it lays the release
the website names to everyone, has that release's own update lay the new tar, and holds that the
new one keeps itself (`release/updated_computer.py`). None of it runs on a pull request.

A release changes no computer: it is taken only where it is named, twice, each by a change of
Rosadelmar's own, in this order. The website names it first to the house's own computers, then, a
day later at the soonest, to everyone; and Rosadelmar pins it last, which is what its own end of a
session and every run's machine run. A change of the wire (`relay.WIRE`) is ordered by its
direction, as written beside `relay.LABS`: for what comes up from a computer, or how a lab starts,
a release whose end reads both numbers is pinned first and the host speaks the new one in a later
release; for what goes down that an older host cannot pass over, the release whose host serves the
new number is held by people's computers before the pin moves to it.

By contributing, you agree that your contribution is licensed under the Apache License 2.0, as
the rest of Durin is.
