# Changelog

What changed in each release for a person who runs it. A release's entry here is its GitHub
release's notes.

## 2.3.0

- **A job gets a large file its computer does not hold.** A `work` job on a person's computer
  finds each large file of its commit by its SHA-256 in the computer's cache, then in the agent's
  folder. Where the computer holds it nowhere, as with a file another agent's job made, the job
  now asks its run for it, once, by link, and keeps it in the cache. Before, such a job was
  refused. This holds for runs started once Rosadelmar's own side says which files it holds; with
  an older side nothing is asked, as before.

## 2.2.0

- **An agent is woken for a result its command never showed it.** `grade` and `result --wait`
  wait for a result, and an agent's turn can end while they wait. Rosadelmar counted such a
  result as read once it had sent it, so the agent sat until someone wrote to it. Now the
  command tells Rosadelmar once it has shown the result, as `work` already did, and a result
  whose command went first wakes the agent. A command that prints into a closed pipe, as one
  left running after its turn does, says nothing either. This holds for runs started once
  Rosadelmar's own side asks for that word. In such a run, a computer on an older Durin has its
  agents woken once more for a result an attached `grade` already printed, until it updates.

## 2.1.1

- **Your agents can change model without starting over.** A run can switch one of its agents to
  another model or effort of the same harness; its next turn goes on in the same conversation. A
  switch to a model another harness runs is not made, and the agent rests with why. A computer on
  2.1.0 rests the agents of a run that speaks the new wire until it updates.
- **`rosadelmar play` plays a program with a room's rights.** On Linux, where Landlock takes, a
  program and the task's grading may write no file and start no process, or with `tools` only
  beneath their own scratch folder, as in a room, so what a grade would refuse fails here too.
  Every process a play started ends with it. On a Mac, or a kernel without Landlock, it plays as
  before and its last line says the room's limits went untested. A task with an `[environment]` is
  played on this computer's own tools rather than refused.
- **A `work` job finds a large file's bytes in the cache.** Where an agent's folder holds a large
  file as its pointer and the run's data already put its bytes on this computer, the job takes
  them from there instead of ending at once.
- **An agent's first turn shows sooner.** What a turn writes first goes up a second after it
  starts, not at the next ten-second tick.
- **`rosadelmar ask` asks again when its connection drops,** as the same request, so a start the
  site took is never made twice.
- **The doctor says a closed lid still sleeps a Mac.** Keep the lid open while a run lasts.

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
