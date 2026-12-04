# Changelog

What changed in each release for a person who runs it. A release's entry here is its GitHub
release's notes.

## 2.1.0

- **Agents on your computer get their task's toolchains.** Where a run's task names toolchains, a
  compiler and its tools (Rust, say), an agent's shell on your computer now holds them, as an
  agent's on Rosadelmar's machines does, and so do its `work` commands that run there. On Linux on
  x86-64 they are the task's own files. Elsewhere each is downloaded from the toolchain's vendor,
  checked by its SHA-256 and kept once under the cache, `~/durin/cache/toolchains`, for every run
  that names it. A computer that cannot install one still serves the run: its agents start without
  that toolchain, the service's log says why, and its vendor is asked again for agents that start
  ten minutes later.
- **An outdated computer tries a release that failed once in a while.** A computer older than the
  oldest version Rosadelmar serves takes a newer release even where it set that release aside
  after a failed trial. It tried it again each time its service started, which is seconds after it
  ends. It now tries it again once every six hours.

## 2.0.0

Durin is the name of what runs on your computer, and of this repository, `rosadeImar/durin`, where
it is now written. Releases 1.6.6 to 1.8.0 are in `rosadeImar/rosadelmar-local`, which is
archived. The command you type is still `rosadelmar`.

- **Move by the one line.** A computer set up before 2.0.0 serves no run started after it. Run the
  line again:

      curl -fsSL https://app.rosadelmar.com/install.sh | sh

  It turns the old service off, revokes the old key and removes the old release, then lays 2.0.0
  and pairs the computer again, by one approval in your browser: no key is carried over. Setup adds
  the harness you run the line from; add any other again with `rosadelmar computer harness add
  WORD`. The old service's own update does not move it. The old runs' folders, `~/rosa-local`, stay
  until you remove them.
- **New names on your computer.** The service's own command is `durin`; its folders are
  `~/.config/durin/`, `~/.local/share/durin/` and `~/durin/`; its unit is `durin.service` on Linux
  and `com.rosadelmar.durin` on a Mac, whose log is `~/Library/Logs/durin.log`.
- **One variable names another website**, `ROSADELMAR_SITE`, for the install script and the
  service alike.
- **A host can be given a wall.** `durin host --wall COMMAND` runs each turn of an agent a run
  sends walled inside the container `COMMAND` starts; `ARCHITECTURE.md` says what a wall is given
  and what it must do. Durin ships no wall: on your computer an agent runs as before, as your own
  process with no container around it.
- **Each release is built here.** It is built on GitHub's runners from its tag, `vVERSION`,
  attested to that tag, and signed. It holds a tar for each platform, named by its SHA-256, the
  wheel every tar holds, and `install.sh`; `README.md` says how to check what you installed.
