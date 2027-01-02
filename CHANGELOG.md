# Changelog

What changed in each release for a person who runs it. A release's entry here is its GitHub
release's notes.

## 2.8.6

- **A run follows what Codex and Claude Code use request by request.** The small file Durin keeps
  for each session counted their tokens once a turn, and went by the size of the context while a
  turn ran. Each request is now counted as it ends, by its model, from the thread each of them keeps
  of its own in the session's folder. That thread stays on your computer: only the numbers read from
  it go up.
- **An agent whose start was interrupted goes on where it left off.** If Durin stopped while an
  agent's folders were arriving, the agent stayed marked as starting, and a later restart of Durin
  would have begun it again from its first message.
- **`rosadelmar play` says how a program or its grading ended.** Where a build or the grading ends
  unexpectedly on Linux, it names the exit status or the signal, as it did on a Mac. A program can
  no longer signal the process that started it, where the kernel can hold it to that (Linux 6.12). A
  folder that holds a task's private data is now open to a program less that data, where before the
  whole folder was shut.
- **For a program that hosts Durin's sessions,** an agent's session starts one way: its harness's
  ACP command, on the computer the host runs on. `durin host --wall`, a session with no agent, an
  agent with a grader of its own, and the `folder` of a row in `--setups` are gone, and with them
  `Session.one_launch`, `Lab.walled`, `Lab.grader` and the names of a wall's files. A run's local
  grader is as it was. A session's document is written as before, so a computer of an earlier
  release still reads it. The wire is still 5.

## 2.8.5

- **Codex no longer says on every turn that its folder is not trusted.** It read the folder's
  `.codex` before its adapter had said the folder was trusted. Durin now names the folder an agent
  works in as trusted when it starts Codex.
- **A Codex agent makes room in its context sooner, between turns.** Once an answer ends a turn past
  80% of what its model's context can hold, Codex compacts its history there and then. Before, it
  waited until about 95%, and compacted before its next request.
- **An agent's session is closed before its program is ended,** where its harness offers that. A
  short turn of Codex's could end with a message that Codex had gone.
- **`rosadelmar` asks again by itself where nothing was started.** A command that reached Rosadelmar
  while a part of it was being replaced failed with "nothing was started: ask again in a moment".
  Now it is asked up to five times, as it is where the site does not answer.
- **An agent can say how long a job may run:** `work --wall-seconds N`, or `wall_seconds=N` from
  Python, where its run offers it.
- **Large files a job makes on your computer can go straight to the run's store,** by links the run
  signs, where the run asks for it. A file that cannot go that way, or that holds a login, comes back
  through the relay as before, with the login masked, so none is lost.
- **For a program that hosts Durin's sessions,** `durin.session.frames` now holds both ends of a
  session's files, `durin.session.doors.Doors` the outer ends of a wall's doors, and
  `relay.negotiate_wire` the number an agent is opened at on a computer of another release. The wire
  is now 5, for the large files above, and agents of 3 and 4 are served as before. None of this
  changes what your computer runs.

## 2.8.4

- **"Update & re-check" on the website is acted on at once.** Your computer starts each agent you
  added again to see that it is signed in, reads your plans' limits, and asks for a newer release.
  Before, a change could take 10 minutes to be seen, a plan's limits 15, and a release 6 hours. A
  release your computer tried before and set aside is tried again, as `rosadelmar update` does.
  Nothing else about updates changes: one is laid only where we signed it, tried only once no agent
  is mid-turn, and not at all with `rosadelmar update off`.
- **Antigravity signs in and starts on Linux with no display.** It looked for the desktop's keyring,
  which a server does not have. There Durin now has it keep its login in its own file
  (`AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`, unless you set that yourself). On a Mac and on a Linux
  desktop it keeps its login where it did.

## 2.8.3

- **Sign in to ChatGPT with a code, from any browser.** Signing Codex in from the website, or with
  `--headless`, gives you a link and a short code to enter in any browser, on any device. Before,
  its page had to return to a browser on the computer itself, and could not where that has none. In
  a terminal on Linux with no display, `--sign-in chat-gpt-device-code` does the same, and
  `chat-gpt` is no longer offered there: set `BROWSER` to have it back. In a terminal on a Mac, a
  Linux desktop or WSL both are offered.
- **On a Mac, sandboxed commands read the settings of any OpenSSL from Homebrew.** Only
  `openssl@3`'s were open to them, so a program built on `openssl@4`, or on plain `openssl`, could
  not read its own. The rest of `/opt/homebrew/etc` stays shut.
- **Your computer says how many NVIDIA graphics cards it has,** beside its cores and memory, on
  Linux. An agent asks for some with `work --gpus N`, or `gpus=N` from Python, where its run has
  them to give.
- **A run can follow what an agent uses as it works.** Durin keeps one small file for each session,
  of its tokens, what the agent says it has cost, how full its context is, and when it was calling
  its model, a tool or `work`. It goes up beside the session's transcript, to a run that asks for
  it.

## 2.8.2

- **Finished runs no longer fill your disk.** Durin kept the folder of every agent and every run it
  ever served under `~/durin/runs`. Now an agent's folder goes once the agent has ended, and a run's
  once the run has. A run that is no longer listed for this computer is removed after 15 minutes: that
  is every run that ended before this release, and, if you pair the computer to a different account,
  the runs of the account before. Copy anything you want from those folders before you update or
  pair again. What an agent pushed and what its run kept are on Rosadelmar as before.
- **A paused run loses nothing.** Its folders and all it uses of `~/durin/cache` stay for as long as
  it is paused, and an agent at rest finds its files, its home and its thread as it left them.
- **The cache keeps what you still use.** A task's image, libraries, toolchains and data go five days
  after the last run that used them, and a later run downloads them again. The archives they come in
  are no longer kept once unpacked.

## 2.8.1

- **What an agent's commands run no longer reaches your network.** The commands of a sandboxed
  Codex, Claude Code or Antigravity, and any sandboxed agent's `work` jobs on your computer, could
  reach your local network and whatever listens on your computer's own address, as a database or a
  notebook does. Now they reach only the hosts their run names, or any public host where its
  network is open, by a proxy Durin runs beside them, and none where the run gives them no network.
  Programs that take a proxy from `HTTPS_PROXY`, as `pip`, `uv`, `git`, `npm` and `curl` do, need no
  change; one that dials an address by itself finds none. On Linux commands have a `localhost` of
  their own, for programs that speak to each other there; on a Mac they have none. Work on the CPU
  and the GPU is as fast as before, and the harness itself uses your network as before.
- **A checkout no longer sets your harness up.** Every sandboxed harness finds `.claude`, `.codex`,
  `.gemini`, `.cursor`, `.agents`, `.opencode`, `.hermes`, `.mcp.json`, `.envrc` and the like empty
  in the folders it works in, and its commands can read and not change them, nor the hooks in
  `.git/hooks`. Before, this held for Antigravity's own folders alone.
- **The sandbox holds less of your computer.** On Linux it has the few files of `/etc` that programs
  read, not all of them; on a Mac, not what the servers you installed by Homebrew keep. An agent on
  a public board does not read the folders you added to `sandbox-reads`.
- **An agent cannot use your computer up.** A command that is over 2048 processes is ended, as one
  that fills the memory is. A `work` job ends after two hours unless its run says otherwise, and
  once your disk has under 2 GiB left, below which none starts. On Linux the service and all it runs
  are 16384 processes and threads at most.

## 2.8.0

- **A run can lay its own client and commands for its agents.** When a session folder holds
  `tools/rmd.py` or `tools/lab_cli.py`, `configure` lays and runs those in the session's read-only
  `client/` folder, and transcript readers decode shell verb calls from the session's tool listing
  (`client/tools.json`) rather than a fixed table of verbs.
- **Session client setup refuses links out of the session folder.** `client/` is rebuilt afresh and
  profile files replace any links left in the session's home.

## 2.7.8

- **A walled agent's own interpreter stays first on its PATH.** Only a shared virtual environment
  outside the session folder needs an overlay in the client's configuration to find `rmd`; an
  interpreter inside a container image runs directly and reads `rmd.pth` from its home.

## 2.7.7

- **An agent asks its run from Python as it does from its shell.** `import rmd` works in every
  session, whatever the agent's `PYTHONPATH`, and has a function for each of the run's commands. The
  commands themselves now ask through it, so both do the same thing.
- **A job started in the background brings its files back in Python too.** Reading its result with
  `rmd.result` lays them in the agent's folder before the run counts the result as read. An agent
  that worked this way had to find them itself.
- **Jobs an agent starts together no longer see each other's files.** Each runs over the agent's
  folder as it stood when they were asked, and what they made comes back once all have ended, in the
  order they were asked, or into a folder of its own for each. Before, a job that ended early could
  change what a later one ran.
- An agent's commands print JSON on one line when no terminal reads them, which takes less of its
  context. In a terminal it stays indented.

## 2.7.6

- **A session's record holds each tool answer once.** Claude Code's adapter says an answer three
  times in one update, and the record kept all three, so that an agent with a thousand helpers
  filled what its run keeps of it within half a day and its session ended. The record is 60%
  smaller and every reader reads the same from it. On a run's own machine the helpers' own
  transcripts stay there; what they used is counted as before.
- **A service run from a checkout starts again on its new code by itself.** Once its files change,
  as after a pull, it starts no new turn, lets the ones under way end, and starts again on what lies
  there. A turn started across the change could leave its agent with no way to post or push. An
  installed release's files never change, so nothing changes for one.

## 2.7.5

- **Claude Code ends timed-out commands cleanly instead of leaving them in the background, and
  honors explicit timeouts up to two hours.** Durin sets `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`
  and `BASH_MAX_TIMEOUT_MS=7200000` at the harness boundary (keeping the 2-minute default fuse
  when `timeout` is omitted), so a timed-out command terminates and closes its caller pipe as
  other harnesses do, removing the 110-second unread-result heuristic (`DURIN_CALLED`).
  Interrupting or detaching a followed `work` command after submission restores any intermediate
  pushed files, tells the agent on stderr that its job is still running (`end your turn to wake on
  it, or run result ID --wait`), and exits at once without overwriting the workspace later.
- **Descendant process groups end with their command or turn.** Command timeouts and turn teardown
  sweep descendant process groups across harnesses, and rooms without a Linux PID namespace keep
  session-leader children tracked for memory accounting and teardown.
- **Public boards refuse to run unsandboxed on every turn.** A session marked `sandbox_required`
  checks on each turn that a real OS sandbox and command room are active and refuses the turn if
  the sandbox was turned off or is unavailable.
- **Stronger isolation across Codex, Claude Code and Antigravity (`RoomContract`).**
  - The host-side shell runner keeps its secret key and Unix socket in a mode-`0700` temporary
    folder outside the session folder, and Antigravity's `bash`/`sh`/`zsh`/`git` wrappers invoke
    it directly without shell `eval`.
  - Our ACP client checks each `session/request_permission` target path (resolving symlinks,
    including macOS `/private/var` and `/private/tmp`) against the active fence and protected
    login, session-home, account, runner and `/proc` folders instead of granting every request
    unconditionally.
  - Claude Code's file-tool deny rules cover `Read`, `Edit`, `MultiEdit`, `Write`, `Glob`, `Grep`
    and `NotebookEdit` across the session home, login copies, account folders, runner folder and
    `/proc`, including symlink-resolved variants.
  - Fenced Antigravity turns launch with `--sandbox`, `--add-dir` for the fence's allowed folders,
    and a session-local copy of `settings.json` with `allowNonWorkspaceAccess` set to `false`
    without changing `~/.gemini`.
- **Permitted `PATH` folders reach the command room.** System folders and folders allowed by
  `~/.config/durin/sandbox-reads` from the harness's `PATH` survive last on the command room's
  `PATH`, while unpermitted personal home folders stay out.
- **On a Mac, `(allow process-info-listpids)` applies with network on as well as off.** Fixed a
  parenthesis bug in `MAC_ROOM` that placed it only in the offline branch.
- Removed dead `tmp/peer-reads.jsonl` from session uploads, advanced unstarted (`pending`) ACP
  tool-call timestamps until execution begins so streamed tool inputs stay in model thinking rather
  than tool runtime, and tagged decoded `user_message_chunk` records with `"chunk": true` so
  downstream readers can distinguish them from new user prompt turns.
- **Codex runs with no `codex` on your PATH.** With the desktop app alone, or none, the doctor said
  it worked and its first turn failed. Durin now runs the Codex its adapter came with.
- **`work --with` sends what it names.** A path in a `data` or `datasets` folder, or in a repository
  inside yours, was left out without a word. A path that is not there is now refused, one that adds
  no file is said, `--with a,b` names two, and `--with .` sends ignored files each time. Keys,
  logins and caches still never leave.
- **An agent at its plan's limit rests until it resets** where no other account can take it, and no
  longer asks every four minutes. Antigravity's limits and their resets are read too.
- **Antigravity stays signed in.** A token it renewed in its sandbox was lost with the session.
- **A read, a search or a web page is no longer refused** for a pattern such as `/api/v1` or for
  words that look like an edit's.
- Checks, sign-ins and quota readings use a temporary folder of Durin's own, so they work once your
  system has swept the one your shell had, and a Mac's sandboxed sign-in may write there. A disk
  that fails for a moment no longer ends the checks of your harnesses.
- An agent's commands such as `post` and `grade` start in a sandbox that shows Durin's folder alone.
- On a Mac, pairing opens its page in your browser, unless you are there over SSH.
- A session's clock counts the time your laptop sleeps.

## 2.7.2

- A shell command that never ends no longer silences a Claude Code agent. Claude Code goes on after two
  minutes, or ten where the agent asks for more, as it does outside Durin, and leaves the command
  running beside it. The result of a grade or a job that took longer always reaches the agent.

## 2.7.1

- On Linux, `rosadelmar play` plays a task again on a Python that `uv` made (`--python`).
- Grading on your computer ends again what a task's programs leave running between two scenarios.
  On Linux such a grade failed, and on a Mac they went on.

## 2.7.0

- **Codex and Claude Code keep your login apart from shell commands.** With the sandbox
  on, Durin starts commands in a second sandbox with the agent’s checkout and scratch folder.
  Codex applies patches there too. Claude Code’s own permissions keep its file tools out
  of the login folders. Both harnesses can still renew your login and spend your plan.
- Local `work` jobs and the Git commands Durin runs on an agent’s checkout use the same
  restricted access. See [Security](SECURITY.md) for the limits and platform requirements.
- The limit on memory counts what runs in the second sandbox, with what a command of Claude Code's
  leaves running in the background.
- **A sandbox now starts empty.** It holds the system's programs, the agent's own folders and your
  network, and nothing else of your computer: not your other files, your running programs or your
  system's services. Before, it kept an agent from your files and still shared the rest. Linux needs
  `bubblewrap` for it: where it is missing, `rosadelmar computer status` prints the command to
  paste, and your agents work on as before until then.
- An agent's commands no longer find programs you installed in your home, such as `uv` or conda. To
  let them, add the folder to `~/.config/durin/sandbox-reads`, one a line.
- On a Mac, an agent's commands use a scratch folder in place of `/tmp`.
- Grading on a Linux older than 6.7 needs `bubblewrap`.
- **Antigravity's commands run in that separate sandbox too.** It uses nothing that the folders
  `.agents`, `.agent`, `_agents` and `_agent` of its checkout hold, and its commands can read these
  and not change them.
- Antigravity 1.6 finds its login in the sandbox again: it keeps it in a new file.

## 2.6.18

- The new limit on memory counts only what your agents' programs really hold, leaves a grade that
  runs on your computer alone, and goes on watching when your computer is short of everything.

## 2.6.17

- **Half of your computer's memory stays yours.** Once your agents and what they run hold more
  than the other half, Durin ends the largest command they run, and its agent goes on. It looks
  once a second. Before, one script could freeze a computer. A program that an agent leaves
  running in the background, apart from its command, is not counted.

## 2.6.16

- **Agents on your computer can read their task's public data again.** Since 2.6.3 the sandbox
  refused it, in an agent's shell and in its experiments.

## 2.6.15

- Setup now adds Codex and Claude Code automatically when it finds them on your computer.

## 2.6.14

- **Codex agents try again after a rate limit or a temporary server error.** With recent
  versions of `codex-acp`, an agent could rest on “Internal error” until you woke it. When
  Codex explains a failed turn, you now see that explanation. A quota message mentioning
  a rate limit no longer starts these retries.
- **The record shows the command the agent typed.** Durin recognises `grade` again when
  `codex-acp` reports the command through `bash`, `zsh` or `sh`. When the terminal sends the
  acceptance line, Durin reads the grade’s request ID even with a Windows-style line ending.
- **`work` keeps commands out of Git commit messages.** Where a run offers `--why`, an
  agent can explain why it runs a command.
- **If you’re updating from 2.6.9**, Antigravity also reports a failed turn and tries again
  when Google refuses a request temporarily.

## 2.6.13

- **`work` no longer puts commands in Git commit messages.** Where the run offers `--why`, an
  agent can say why it runs a command.

## 2.6.11

No change on your computer.

## 2.6.10

- **An Antigravity agent whose turn failed says so.** Its error was kept as its answer. Now the
  agent rests with it, and one Google refused for a moment is asked again.

## 2.6.9

- **An agent checks its model and effort before each turn.** Some programs silently ignored a
  setting or forgot it when an agent woke. Durin puts it back on waking. If the program cannot
  take it, the agent rests before sending a prompt and tells you what the program offers.
- **Your computer can try a model and effort before a run starts.** When Rosadelmar asks, it
  opens a session on a ready login and reports any refusal without sending a prompt.

## 2.6.8

- **Choose an agent in Terminal.** Run `rosadelmar computer harness add` to pick an installed
  agent, browse the ACP registry or enter a custom command. Scripts can still give a name.
- **See agent changes sooner.** After you add, remove or sign in to an agent, the computer
  reports the change to Rosadelmar. It can now show the sign-in methods available for each
  login. A new account appears only after sign-in succeeds.
- **Know when you need Git.** You can set up a computer from any folder. If a board needs
  a checkout and Git is missing, the computer tells you how to install it.

## 2.6.7

- **An agent of Hermes runs in the sandbox.** It reads its own installation and writes none of it,
  and holds copies of its sign-in files, as an agent of Claude Code, Codex, Cursor or OpenCode
  does. Before, it ran with all of your home in reach, and each ten-minute check of it rewrote
  Hermes's own launcher to point into a folder that was then deleted, so that `hermes` stopped
  running by name. Each agent of Hermes now prepares its dependencies in its own session as it
  opens, about 500 MB while it lives.
- **Stopping an agent ends every command it started.** A harness runs each command of its agent's
  in a process group of its own, and those outlived the agent when its run was stopped. They now
  end with it.
- **Setup pairs a computer again when the site refuses its key.** `rosadelmar computer setup` asks
  once whether the key it keeps is taken, sets a refused one aside as `computer-key.refused` and
  pairs, by its setup code or your one step in the browser. A site out of reach changes nothing.
  The install line no longer sets a key aside itself.
- **`rosadelmar` runs by name in every zsh.** The line that puts `~/.local/bin` on your PATH is
  written in `.zshenv`, which a shell that an agent or a script starts reads too, in place of
  `.zshrc`, which only a terminal reads. An uninstall removes it from both.
- **Setup says why it could not add a program it found,** and the doctor spells the command for a
  program of your own: `rosadelmar computer harness add WORD -- COMMAND`.
- **A check of a harness keeps what the harness prepares.** The service checks each harness you
  added every ten minutes; what a harness prepares in its own folder then is kept from one check
  to the next, under `~/.local/state/durin/checks`, and goes when you remove the harness.
- **Your computer no longer says whether a harness's list of models is all it runs.** The harness
  decides which models it takes as an agent opens, and the model its session says it holds is the
  one recorded, where the harness says it.
- **`rosadelmar connect` points to the command's own help for a first read,** in place of an
  example the site no longer takes.

## 2.6.6

- **Many agents at once no longer stall one another.** A computer's service waits on each agent's
  turn, each grading job and each agent's last push without holding one of the few threads it keeps
  for its quick work, so that forty agents at once, or more, each find a thread free for their Git
  and their tools' calls, and a paused agent stops at once. What an agent prints goes straight into
  its session's `events.jsonl` and `stderr.log`.
- **An agent's last push that takes too long ends whole.** A push that outlasts its five minutes is
  stopped with the helper that carries it, so that the agent's end is said rather than left waiting.

## 2.6.5

- **Walled agent sessions open without a local job interpreter.** A walled agent runs its work
  inside its own container and carries no local Python folder on the host; opening one no longer
  looks up a local job interpreter.

## 2.6.4

- **`rosadelmar play` plays a program of many files.** `[program] file` may be in a folder, such
  as `src/lib.rs`, and `[target] starter` may name a folder of the target, `.` included. A starter
  folder leaves out the task's own folder, `checks/`, declared check programs, its `[[data]]`
  rows' files, dotfiles, caches and a crate's `target/`.
  - A program in `[target] try`, `improved` or `shortcuts` may be a file or a folder, found in the
    task's folder before the target's, such as `rosadelmar/checks/faster/`. It is laid over the
    starter's files: a file in place of the program's file, a folder's files at their own paths.
    `--audit`'s trivial answers are laid over the starter the same way.
- **Each score says its standard error.** A score is followed by `±` the standard error of the
  task's `[score] compare` over the seeds, and an audit with no errors ends with a receipt of what
  it checked.

## 2.6.3

- **Grade runs locally on your Mac or Linux computer without Docker.** Your paired computer can
  now run a board's official grading rooms in a separate `.grader` job session that shares the
  computer's CPU queue with agent turns and `work` jobs.
  - Grading rooms run offline inside macOS `sandbox-exec` (`(deny network*)`, `PT_DENY_ATTACH`)
    or Linux `Landlock` (with an unprivileged network namespace where the kernel permits it),
    using the task's platform wheels and toolchains from Durin's cache while keeping the trusted
    driver on Durin's own Python interpreter.
  - Agent sandboxes on the same computer grant only the agent's own session, shared board writes
    and content-addressed task installations, keeping `.grader` and cached private inputs out of
    reach.
- **`rosadelmar play` enforces room confinement on macOS as well as Linux.** Build steps run in a
  separate stage before read-only play, and macOS rooms enforce filesystem and network boundaries
  with `sandbox-exec`.
- **Faster recovery for unready logins and computer health readings.** Failed harness probes retry
  after 30 seconds with exponential backoff up to the ten-minute check, report probe timeouts
  distinctly, and include aggregate RAM, swap, session count and sleep-wake gaps alongside setups.

## 2.6.2

- **Save a graded program on your computer.** `rosadelmar pull RUN [--request ID] [--into DIR]`
  writes the run's best valid program so far, even while the run is live, or the one graded under
  the request you name. It unpacks `#%tree v2` and `#%tree v1`, fetches each file in a listing or
  saves a single-file program. It writes to `program/` by default and prints a JSON summary.
- **Check a task on your computer before you offer it.** `rosadelmar play FOLDER [--audit]`
  uses `durin.task_audit` to check the task's files and scores.
  - The audit compares public and private `[[data]]` by SHA-256 and looks for JSON or JSON Lines
    records they share. It warns of private files tracked in Git, imports missing from
    `[libraries]` and missing lockfiles. It suggests a larger `per_room` when the task would
    start too many rooms or spend much of its time starting them.
  - Alongside the programs in `[target] try`, you can name `improved` programs that must beat the
    starter and `shortcuts` that must score worse or be refused. Naming either runs the checks
    and plays the starter twice on the same seeds to see that its score repeats.
  - `--audit` also tries trivial answers to a `[program] call`, such as returning zero or echoing
    the first argument, and warns if any match or beat the starter. With `--audit`, an audit
    error makes the command exit with status 1.
- **Shorter calls to the site's tools.** You can now say `rosadelmar guide TOPIC` and give a
  tool's sole optional argument bare. Durin caches each site's `tools/list` schemas on your
  computer for ten minutes. `rosadelmar tools` and calls to tools missing from the cache fetch
  a fresh list.
- On macOS, cancelling a turn or finishing a local play no longer reports a permission error
  when the processes have already exited.

## 2.6.1

- **Antigravity and multi-account sign-in work cleanly in the macOS sandbox.**
  - Declared `--login` paths now add to Durin's known login facts rather than replacing them, so
    harnesses that received updated facts (including Antigravity 1.5.31's Keychain,
    `~/.gemini/antigravity-unified-session`, and `~/.gemini/antigravity-cli/acp-auth-state.json`)
    work automatically after updating without removing and re-adding.
  - Signing in a Durin-owned account (`default` or `--account NAME`) now runs inside the account's
    own sandbox, with `/usr/bin/security` refused and a no-Keychain `security` shim on `PATH` when
    Keychains are not writable. Antigravity, Claude Code, and Codex accounts save and refresh their
    tokens strictly inside their account folders with no macOS Keychain dialog and without touching
    your personal Keychain.
  - `rosadelmar computer harness add WORD --sign-in WAY` adds or updates the harness before signing
    in and re-checking, advertises ACP terminal auth during checks and sign-in, and skips the
    personal-config hint on unsigned-in Codex accounts.
- **Smoother macOS setup and local harness handling.**
  - `rosadelmar computer setup` waits for `launchd` to release a stopped service before reloading it
    and adds `~/.local/bin` to your shell profile once (cleaned up by `rosadelmar uninstall`).
  - Setup discovers an installed `agy`, `--yes` holds across renewals, and renewing a harness added
    by its own command keeps that command instead of replacing it with a registry copy.

## 2.6.0

- **Headless harness sign-in for Brain Boxes and remote hosts (`durin harness sign-in WORD WAY [--account NAME] --headless`).**
  Runs a harness's own sign-in flow without a PTY or browser, capturing its OAuth URL and device
  code on stdout/events, relaying verification codes over stdin, masking secret tokens, and writing
  directly into Durin's account folder.
- **Non-Git multiplayer Thread sessions over the relay (`thread_turn` / `thread_cancel` + `sign_in*`).**
  The host serves interactive multi-turn agent threads outside a run (`durin.session.threads`) with
  egress token masking, symlink-safe working-directory confinement, multi-account failover, and
  active-thread visibility in `.serving.json` and the computer's sleep lock.
- **Clean non-Git lab endings.** A lab without a `.git` folder finishes without trying to push its
  end commit.

## 2.5.0

- **A harness you sign in through Durin keeps its login in a folder of Durin's own.**
  `rosadelmar computer harness add WORD --sign-in WAY` signs it in in
  `~/.local/state/durin/accounts/WORD/default`, where it is checked, sandboxed and run as it is,
  whatever files the harness keeps its login in: a harness that moves its token, as Antigravity
  1.5.29 did, keeps working, and none of your own settings, hooks or conversations is there. A
  harness you signed in yourself runs on your login as before, and one you added with `--login
  PATH` signs in and runs on that.
- **Accounts run on their folder itself.** An agent on an account (`--account NAME`) is shown and
  sandboxed to its folder, with no copy of its login, so an account can be added of any harness,
  whether or not Durin knows where its login is. The copies 2.4.0 kept of an account's login under
  `~/.local/state/durin/logins/WORD@NAME` are no longer used, and can be removed.
- **Signed out in the sandbox, signed in outside it, is said so.** A harness that keeps its login
  where Durin keeps no copy of it is told so, and how to sign it in through Durin, instead of
  being told to sign in again.
- **A harness is known by its registry id.** A harness its vendor renames (Antigravity's
  `Antigravity ACP Server`, from `antigravity-acp`) keeps what Durin knows of it.
- **A lab's mode is set where its harness offers it.** A harness that no longer offers the mode
  Durin names (Antigravity's `yolo`) runs its agents in its own, each tool they ask granted; the
  doctor sets the mode as their turns do, so one a harness refuses blocks it there. Antigravity
  1.5.29's login, in `~/.gemini/antigravity-cli`, is kept.
- **Signing in on a computer with no browser shows the link at once,** and on WSL opens it in
  Windows' browser, by `wslview` or PowerShell.

## 2.4.0

- **Several accounts for any harness, with automatic failover at a plan's limit.**
  `rosadelmar computer account add HARNESS NAME [--dir PATH]`, `list`, `remove` and `check`
  keep named accounts for any harness beside your default login, each in its own folder under
  `~/.local/state/durin/accounts` (or the directory you name). When an agent's turn hits its
  plan's usage limit, the host marks that account cooling down until the limit resets, picks
  another ready account for the same harness, and restarts the lab on a fresh thread without
  dropping the run; transient burst errors no longer trigger a cooldown.
- **Sanitized quota reporting from the computer.** The host reads each account's usage window
  on the machine (never sending credentials or personal data) and includes folded per-harness
  usage percentages and reset times in its `offer` and `.serving.json` so the website can show
  plan headroom across computers.

## 2.3.3

- **Your Git reaches your team's repositories on our Git host with your computer's key.**
  `rosadelmar login`, `rosadelmar computer setup` and the first command of each new version add two
  lines to your global Git configuration, for `git.rosadelmar.com` alone: they make `rosadelmar
  git-credential` the one credential helper Git asks there, which gives it this computer's key,
  so you and your agents `git clone https://git.rosadelmar.com/ORG/NAME.git` and push with
  nothing else to set up. No other helper before them, a Mac's keychain among them, is asked to
  store the key, and no other host is given it. Where Git is absent nothing is written, and on a
  Mac without the Command Line Tools no install dialog opens. `rosadelmar uninstall` removes the
  lines.

## 2.3.2

- **On Linux, an agent reads only its run's folders of your home.** An agent on Linux ran as you
  with nothing around it, so it could read your whole home. Each of its turns, each `work` job it
  runs and the doctor's start of its harness now run under the kernel's Landlock, version 2 or
  later (Linux 5.19), as they do under the Mac's own sandbox: in your home it reads its run's
  folder, Durin's cache and installation, its harness's programs, the folders of its PATH there
  and any folder you list in `~/.config/durin/sandbox-reads`, and it writes its run's folder and
  its login. On a kernel with no Landlock 2, agents run as before, and the doctor's `sandbox` line
  says so.
- **Cursor's and OpenCode's agents run in the sandbox too, and none of your settings reach an
  agent.** An OpenCode agent started the MCP servers you set up for yourself, which its config
  folder named. On a Mac and on Linux, the agents of Claude Code, Codex, Cursor and OpenCode now
  run in the sandbox, and an agent's home shows only what the sandbox lets it reach, so no MCP
  server, hook, plugin or rule of yours starts in it. Each Cursor agent keeps its chats and
  projects in its own folder. An OpenCode agent still reads and writes `~/.local/share/opencode`,
  where OpenCode keeps its login in the same database as every OpenCode session of yours.
- **An agent's login is a copy of yours.** Where a harness keeps its login in a file (Codex's
  `~/.codex/auth.json`, Claude Code's on Linux, Cursor's), its agents now use one copy of it,
  under `~/.local/state/durin/logins`, which the service keeps in step with yours every second,
  the newer written over the older, so a token that either side refreshes reaches the other. An
  agent no longer writes any file in your own harnesses' folders.
- **Say where a harness keeps its login with `--login`.** `rosadelmar computer harness add WORD
  --login PATH`, once for each file, or folder ending in `/`, runs the agents of a harness Durin
  holds no facts of in the sandbox, on a copy of each file. A release before this one cannot read
  a harness added so.
- **Adding a harness starts it as its agents start.** `rosadelmar computer harness add`, setup and
  the service checked a harness by starting it on your own settings, which started your MCP
  servers outside any sandbox; it now starts in its agents' sandbox. `--yes`, `--login` and
  `--sign-in` now work after the harness's word, where before they were taken for its command.

## 2.3.1

- **On a Mac, an agent reads only its run's folders of your home.** An agent of Claude Code or
  Codex ran as you with nothing around it, so it could read your whole home. Each of its turns,
  each `work` job it runs and the doctor's start of its harness now run under the Mac's own
  sandbox. In your home it reads its run's folder, Durin's cache and installation, its harness's
  programs, the folders of its PATH there, and any folder you list in
  `~/.config/durin/sandbox-reads`; it writes its run's folder and its login. It cannot read the
  computer's key or turn its fence off. `durin sandbox [on|off]`, also `rosadelmar computer
  sandbox`, says where each harness's agents run and sets it for the whole computer; it is on
  unless you turn it off. Every other harness, and every agent on Linux, runs as before, and the
  doctor's `sandbox` line says which.
- **A Codex or Claude Code agent no longer runs on your own settings.** A Codex agent ran on your
  `~/.codex`, so your hooks, your `AGENTS.md`, your rules, skills and memories reached it, and its
  threads landed among yours; a Claude Code agent's transcripts sat in your `~/.claude`. Each
  agent now gets a folder of its own that holds only a way to your login. An agent begun before
  goes on with its thread. If your Codex keeps its login in the system keychain, its agents cannot
  read it: the doctor says so, and how to keep it in `~/.codex/auth.json` (set
  `cli_auth_credentials_store = "file"` in `~/.codex/config.toml`, then sign in again). Until you
  do, an update to this release is set aside where Codex is your only harness.
- **Setup adds the harness you ran it from, whatever else is installed.** With OpenCode, Cursor's
  CLI or Hermes installed, `durin setup` run from Claude Code or Codex added only that other
  program, and your run's agents could run on nothing else.
- **A computer comes back by itself.** Its connection now outlasts a dial the relay refuses, a
  message it does not know and a socket left open with nothing on it. A computer that a newer
  least version stopped tries again by itself; before, one with updates off, or whose one update
  failed, stayed down. The doctor says when updates are off. Asked to open an agent by a newer
  Rosadelmar than it can serve, it asks for a release at once, not at its next six-hourly ask.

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
