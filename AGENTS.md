# AGENTS

Durin stands between Rosadelmar, a hosted service that runs research, and any harness: Codex,
Claude Code, Cursor, OpenCode, Hermes or any program that speaks the Agent Client Protocol. It is
exactly what a person's computer runs of Rosadelmar: the command `rosadelmar` and the service
`durin`. `README.md` says what it does there and `ARCHITECTURE.md` follows one session through it.

- **Four parts and a command,** in `src/durin/`: `rosadelmar` (all Durin knows of Rosadelmar),
  `harness` (all it knows of a harness), `session` (where the two meet), `computer` (this computer
  as a place agents run), and `cli.py` with `play.py`. What each may import of the others is
  `tests/test_durin_walls.py`'s `WALLS`; a change that needs another import changes the walls in
  the same pull request, and says why.
- **Durin imports itself, the standard library, `msgspec`, `websockets` and the verifier it
  carries.** It reads and writes JSON through `durin._json`. A new library is a line of
  `pyproject.toml` and of `uv.lock`, and every computer's release carries it.
- **Never edit `src/verifier/` here.** It is written in `rosadeImar/verifier`: change it there and
  move the pin, `release/verifier.toml`, with `release/verifier_pin.py` (`--commit REV`, or
  `--local PATH` while you work on both, which no pull request passes with).
- **What crosses the relay is on record** in `examples/relay/`, one real document of each message
  Durin's ends say and read there (`tests/test_examples.py`). The examples only grow: a change of a
  message's shape adds `KIND.N.json` beside the last, which stays.
- **Test only what is ours:** a test proves one promise someone relies on, once, at the code that
  decides it, and never a platform, a library or a harness's own behaviour. The scripted agent
  (`tests/support/scripted_harness.py`) stands in for every harness.
- **Words for a stranger.** These pages say *agent*; the code says *lab*.
- **A commit names no host, plan, study or person of Rosadelmar's,** in its files or its message.
  `tests/test_scrubbed.py` holds the files to it.
- **The check** (`CONTRIBUTING.md`): `uv run ruff check`, `uv run ruff format --check`, `uv run
  pytest`, and a build. The clean-computer check runs on a runner, never on a person's computer.
