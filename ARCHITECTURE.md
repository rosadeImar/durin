# Architecture

Durin is one package, `durin`, in four parts and a command. Each part imports of the others only
what `tests/test_durin_walls.py` allows:

- `durin.rosadelmar` is all Durin knows of Rosadelmar: where the site and the relay are, this
  computer's pairing, the relay's connection, what moves a file by the links a run signs
  (`links`), releases and updates, and Git's credential helper for its Git host (`git`). It
  imports nothing else of Durin.
- `durin.harness` is all Durin knows of a harness: the record every harness is
  (`adapter.Adapter`), the harnesses added on this computer (`harnesses`), the facts of a few, as
  data (`facts/`), and our client of the Agent Client Protocol (`acp_client`). Nothing outside
  this part names a harness.
- `durin.session` is where the two meet: one agent's session, its turns, the shell that holds
  the run's commands, and what they reach of the network. It knows a harness only as a record and the harnesses added here.
- `durin.computer` is this computer as a place agents run: the host that serves a run's sessions,
  the setups it offers, its service and its doctor. It is the one part that uses all three.
- `durin.cli` is the command, `rosadelmar`. Its `durin.pull` saves a graded program through the
  site's tools. Its `durin.play` plays a task's folder with `verifier`, which builds and grades each
  program in confined processes and checks the task's files and the resulting scores.

Beside it Durin carries one package it does not own, `verifier`, which imports the standard library
alone, so that a task's own Python runs it. It is written in a repository of its own:
`release/verifier.toml` names the commit it is of, and `release/verifier_pin.py` alone lays it.

The package itself, `durin`, holds its version and its JSON, `durin._json` (msgspec's decoder,
the standard library's output), which every part imports. The code calls one agent a *lab*: its
folder, its session and its turns.

## One session, from end to end

1. **The computer pairs.** `rosadelmar computer setup` (`durin.computer.cli`) asks the site to pair
   this computer by RFC 8628's device flow, which its person approves in a browser, or by a setup
   code the site made for them (`durin.rosadelmar.pair`). The key it is given is kept at
   `~/.config/durin/computer-key`, readable by its user alone. Setup then turns the service on
   (`durin.computer.service`: a systemd user unit, `durin.service`, on Linux, a LaunchAgent,
   `com.rosadelmar.durin`, on a Mac) and waits for the doctor (`durin.computer.doctor`).
2. **The service dials the relay.** The service runs the host (`durin.computer.host`). It reads the
   site's document (`durin.rosadelmar.site`, at `/.well-known/durin.json`), which names the relay,
   the oldest version the relay serves and each platform's release, and dials the relay with the
   key (`durin.rosadelmar.relay`). It says which setups it offers: each harness added here, with
   the models it lists (`durin.computer.setups`). On the computer's private connection, optional
   `checking: true` distinguishes the first check in progress from an empty list. Optional
   `sign_in` names the methods that each setup offers, including ways to add another login.
   An empty list means the signed-out agent offers no method. Changes to a program or its
   accounts trigger a fresh check and wake the sender. The relay lists the runs that want this
   computer.
   Locally, the host records how much memory is left here and each agent holds
   (`durin.computer.resources`) in `.serving.json` for `durin status` to print. While an agent
   works, it looks every second at what all agents here and their commands hold together, and
   ends the largest command once that is over half of the computer's memory, and any that is over
   `resources.MOST_PROCESSES` processes (`resources.keep`). On Linux its unit holds the service and
   all it runs to a share of the memory and a number of tasks (`durin.computer.service`).
3. **A run opens a session.** Rosadelmar's end of the run sends an `open` frame through the relay:
   the agent's model and effort, the harness it runs on, its folders and the files they hold, its
   network and its texts. Frames carry a session's files both ways, and `durin.session.frames`
   holds both ends of that: what the computer sends up, and what Rosadelmar's end lays here and the
   boundary it writes what comes up through (`Receiver`).
4. **The host lays its folders.** It asks for the files this computer lacks, which come in frames
   or by a link the run signs (`durin.rosadelmar.links`), keeps each once by its SHA-256 in its
   cache (`host.Cache`), and lays the agent's folders from there under `~/durin/runs/RUN`. A task's
   image is extracted once by the standard library alone (`durin.computer.erofs`), its download not
   kept, and the agent's `python` is made from Durin's own, with the task's libraries. The task's
   toolchains go on the agent's PATH: the image's own, on a computer of the platform the image holds
   programs for, else each the task names files of for this computer's platform, downloaded from its
   vendor, kept once it is the file its SHA-256 names and unpacked by the standard library alone,
   nothing of it run (`host.Cache.toolchain`). One the computer cannot have is left out, and the
   agent starts without it.
5. **The harness starts it.** The session runs its turns (`durin.session.session_program.turns`).
   Each turn is one process of our ACP client (`durin.harness.acp_client`) around the harness's own
   command (`durin.harness.harnesses`), in the agent's folder, as the computer's own user, tied so
   that it ends with the host (`durin.session.isolation`). When a fence is active, the client checks
   every `session/request_permission` target path against the turn's `RoomContract` (resolving
   symlinks) and refuses out-of-fence or protected paths, granting allowed requests once so later
   paths are checked too; unfenced runs grant as before. The client keeps each message as a line of
   the session's record.
6. **The agent works in its shell.** Each of the run's verbs is a function of the session's client
   (`durin.session.rmd`) and a command on the shell's PATH that asks through it
   (`durin.session.lab_cli`): `grade` grades a commit the agent pushed, `work` runs a command as a
   job over a commit, on Rosadelmar's machines or, as the run says, on this computer
   (`durin.session.jobs`, which ends one past its time, or once the disk is nearly full), and
   `post` and `board` share what it tried with the run's other agents. Where the run asks for it, a
   job's large outputs go from this computer to the run's store by links the run signs
   (`host.Cache.put`), and one that cannot, or that holds a login, goes in frames, masked.
   The client is one file of the standard library alone, laid in the session beside its settings,
   where the agent's Python finds it (`import rmd`) whatever its `PYTHONPATH`. It asks the
   session's socket, which the host carries to Rosadelmar, and owns a job from end to end: the
   commit of the agent's folder, its large files, and the files it brings back, laid before the
   result is said to be read. Jobs asked together (`rmd.parallel`) run over one commit, and their
   files are laid once all have ended.
   A run may lay its own client and commands in the session's folder, `tools/rmd.py` and
   `tools/lab_cli.py`. `lab_cli.configure` then copies them into the session's `client/`, which the
   agent's room holds read-only, and the shell runs them in place of this release's: they use the
   standard library and each other alone, so a run's verbs change with no release of Durin. A
   transcript's verbs are read by the listing kept there too, `client/tools.json`
   (`session_program.decoder`).
   Where the run's listing names `why`, `work` shows `--why` and sends the reason with the command,
   required or optional as the listing says. Elsewhere it accepts the flag and leaves the reason out
   of the request. Every commit `work` makes has the same message, `Work snapshot`.
   The agent's Git reaches the run's repository through the same socket, by a remote helper
   (`durin.session.session_mcp`).
7. **What it writes goes up, masked.** As a turn runs, what changed in the session's files goes up
   (`frames.up_files`): its transcript, its Git's reflogs and its jobs' outputs. Before a file
   leaves, every login token and key whose shape Durin knows is masked to its length
   (`durin.session.mask`). To an end that takes it, `lab-telemetry.json` goes up beside them
   (`durin.session.telemetry`): one small file, folded from what the transcripts gained since the
   last time, of the tokens the agent has used, what it says its session cost, its context, and when
   it was calling its model, a tool or `work`, so that a page shows a running session without its
   transcripts. It holds no price of a model's.
8. **It rests.** A turn that ends with nothing pending rests, and calls no model while it rests. A
   post, a note to the run, or a person's word wakes it on the same thread; a turn that failed
   rests until a person brings it back. When the run ends, so does the session.

## What stays on the disk, and until when

What is kept follows from how an agent and its run stand, never from how full the disk is, and only
the host removes it (`durin.computer.host`):

- **An agent's folder,** with its home, its scratch and its jobs, stays whole while the agent works
  or rests. It goes once the agent has ended and the relay has said it has all the agent sent,
  however long that takes (`host._served`); where the host stopped before then, it goes with the
  run. How it ended stays in `RUN/.held`, for a run that asks again.
- **A run's folder** stays while the relay lists the run for this computer, which it does for as long
  as the run is paused. It goes two minutes after a list says the run ended, or once the lists have
  left the run out for fifteen minutes, and its sessions have stopped (`host._serving`). The second
  wait is there because the relay's end, starting again, brings its list in pieces, and a run may be
  missing from the first of them; it also takes the runs that ended while the computer was away for
  more than a day. A list that does not come removes nothing and begins both waits again, and
  nothing goes that is not a folder a host made for a run: a thread's folder stays.
- **The cache** (`host.Cache`) keeps files, images, libraries and toolchains, and no archive it
  unpacked. A run holds each entry it uses, by an empty file in `RUN/.held-cache`, and an entry goes
  five days after the last run that held it (`Cache.collect`). `.used.json` in the cache says when
  each was last seen held, or first seen where none held it. A run from before 2.8.2 has no
  `.held-cache` until it is opened again, and until then every entry stays. The host looks at its
  first list, as a run goes, and every hour.

A folder is renamed `.gone-ID` before it is deleted, so that none is ever found half there, and the
host ends what a stop left of that when it next runs.

## A run's local grader

A computer that can fence grading rooms says `"grader": true` in its word. A run opens one
job session there with `wire: relay.OTHERS`, `wakes: false` and `session.kind: "grader"`. It
uses the same `world` as an agent. The session's optional `environment`, `path` and `libraries`
describe its task in the same format as an agent's. Its root for `lay` and job paths is
`ROOT/RUN/.grader`. No setup, harness, bridge or turn takes part. The host serves `job` frames
until `stop`, including the usual requests for links and replay of jobs after a restart.

The driver runs on Durin's Python. It starts each room with its own `isolation.Fence` and
`RESEARCH_ROOM_PYTHON`, the installed task interpreter or Durin's Python for a task without
libraries. `COMPUTE_TASK` names the extracted image when there is one. The task interpreter,
scripts and native toolchains come first on `PATH`. The run supplies the driver and reads its
results. Durin schedules these jobs on the same queue as agents' `work` jobs.

## Harnesses are data

A harness is any program that speaks ACP. In a terminal `rosadelmar computer harness add` offers
installed programs, ACP registry entries and a custom command. It uses the same operation as
`add WORD` in a script (`durin.harness.harnesses`). Durin fetches what ACP's registry lists at
the version it lists, or takes a command already on the computer (`add WORD -- COMMAND...`),
checks that it opens a session, and keeps it as one file under `~/.local/share/durin/harnesses`,
beside what it fetched. What Durin knows of a few harnesses is a file of data each,
`src/durin/harness/facts/WORD.toml`, found by the registry's id a harness was added by, else by the
names it says of itself: above all, what keeps
its person's own settings and connected accounts out of an agent, which is granted everything it
asks. A harness with no facts requires approval in the terminal or `--yes` in a named command.
Facts for another are one file and a pull request. Where its login is, which facts say and its
person may say as they add it (`--login
PATH`), is what runs its agents in the sandbox on its person's own login: each file of it a copy its
agents share, which the host keeps in step with its person's (`durin.harness.logins`), and each
folder its person's own. A sandboxed check that finds it signed out, where it is signed in outside
the sandbox, says that its login is where Durin keeps no copy of it.

Before each prompt, and in a check that names a model or effort, `acp_client.settle` reads the
session's model, effort and mode in that order. It sets what differs, taking all the options
afresh from each answer, then reads all three again. An agent may take a name it does not list
if it changes what it holds. Where the older list's method answers with nothing, only a listed
value can be set. A lab's mode is set only where offered. A refusal ends the turn before its
prompt. The record keeps what was asked and what the agent holds, each value with its displayed
name. A change during a turn goes in the record too. The next turn restores what was settled,
unless the person has switched settings. Once its turn has ended, an agent that offers to close its
session (ACP's `session/close`) is asked to, and then its stdin closes.

Each check, sign-in and quota reading starts in a folder of Durin's own
(`~/.local/state/durin/tmp`, `harnesses.temporary`), whatever `TMPDIR` names, and leaves nothing
there. A check has a fresh home and an empty working folder in it. Where the facts name a folder of
the harness's own, sandboxed checks of one login take turns on one such folder under
`~/.local/state/durin/checks`, so the harness can reuse what it prepares there. Each agent has its
own in its session.

A harness Durin signs in (`harness add WORD --sign-in WAY`), its person declaring no login of
theirs, keeps its login in a folder of Durin's own, `~/.local/state/durin/accounts/WORD/default`,
and any harness may hold accounts beside it (`harness add WORD --account NAME`): each a folder that
holds a login where its person's home holds theirs, which the harness's own program signs in to
there. A login in a folder of its own is run on that folder itself, whatever files its program
keeps: its agents' home shows the folder's entries in place of their person's, and their sandbox
lets them write it and no other login. Each account is a setup of its own (`WORD/NAME`, `durin.computer.setups`), so
a run deals labs among them as among any rows. The host keeps until when each setup's plan's limit
holds it, as a lab's turn meets it in its harness's words (facts' `limited`) and as its quota
reading says it: a lab opens on a setup no limit holds, and one whose turn met its limit goes on at
once, from its thread, on another of its harness's that can run it (`host._Limits`), or rests where
there is none: only a refusal that is no plan's limit is asked again after a pause. A harness
whose own program says its plan's limits with no model call names it in its facts (`quota`,
Codex's app server); `durin.computer.quota` asks it on the login its agents share and keeps
of its answer numbers and one short word alone, which the host says beside its setups and keeps in
`.serving.json` with each failover.

### Commands apart from the login

For an added harness whose facts name a `room`, the host starts a second sandbox alongside
the sandboxed harness on every turn, including a resume, model change or move to another
account. This also applies to threads outside runs. The host starts both because a Mac cannot
nest its sandbox. A local job and Git reading or pushing the agent’s clone take the command
sandbox too. The run machine’s wall is unchanged.

One function makes every sandbox, `isolation.fenced`, from what a `Fence` names. On Linux it starts
from an empty root: bubblewrap lays in it the system's programs and the paths named, each at its
own place, with processes, `/tmp` and devices of its own, and Landlock's rules hold inside. A room's
first program is a `cat` on a pipe its holder keeps (`isolation.held`); each command enters beside
it (`setns`), started by the host as any other, so that its group, its signals and its memory are
seen from outside. The kernel ends all that is in the room once that pipe closes, however its holder
ends. The harness's room and its commands' have one `/tmp`, the session's `scratch`. On a Mac each command
has a sandbox of its own, all by one profile (`isolation.profile`), closed but for what `MAC_ROOM`
lists and the fence names. Where a Linux
makes no room, the same rules hold without it, and `sandbox.unsandboxed` says so, with the line that
mends it, to the doctor and to the relay.

A room of commands or of a job has none of the computer's network (`Fence.isolated_network`): on
Linux bubblewrap gives it a network of its own, with a loopback and nothing else, and a Mac's profile
allows it no address. The sockets of files its fence names stay, its session's among them. What it
may reach comes by its doors (`durin.session.doors.RoomDoors`), which stand from before its first
command until its turn or its job ends: where the agent's network names hosts, or its checkout's
`origin` is over HTTPS, the host serves an HTTP proxy (`durin.session.proxy`) in its own process,
which carries a connection to a host the network grants, only at a public address it has checked,
or to that origin; and the commands' environment names it (`proxy_environment`). The origin is read
before the agent's first turn, since its clone's settings are the agent's to write after. On Linux
the proxy is at the room's own loopback: `durin.session.door`, run as a program, enters the room's
network and nothing else of it, so that no command sees it or can end it, and carries what comes
there to a Unix socket in a folder of the host's. On a Mac, and on a Linux that makes no room, it is
at one port of the computer's loopback, the one address the sandbox allows. Where there is nothing
to reach there is no proxy. The door and the proxy use the standard library alone, and a wall (below)
may be made of the same two.

One list, `harnesses.WORKSPACE_CONTROL_MASK`, names what a checkout would set any harness up by. In
each folder it works in, `sandbox.fence` makes these empty for the harness (`Fence.empty`) and
read-only for its commands (`Fence.kept`), where there is such a name and where there is none; a
checkout's `.git/hooks` are read-only for both. What a harness reads so in its home its facts name.

- Codex’s `environments.toml` names just that turn’s `exec-server` on loopback, with
  `include_local = false`. The server gets the digest of a one-turn token. Only the harness
  gets the file with the token. When the turn ends Durin removes the file and stops the server.
  On Linux the server listens in the commands' room, and the file names a port of the computer's
  that a door carries there (`doors.served`); on a Mac it may listen, and dial nothing.
  The server is the `codex` on the harness's PATH, else the one its adapter came with (its facts'
  `bundled`), which the doctor starts too.
- Claude Code’s `CLAUDE_CODE_SHELL_PREFIX` calls `computer.shell`, which holds one room for the
  turn. The host listens on a Unix socket beside the per-turn key in a mode-`0700` temporary folder
  outside the session folder (readable only by the harness's outer fence, never the command room).
  The caller passes
  the working folder, command, environment without the harness’s keys and three file
  descriptors. The host starts the process in its own group and returns its status. What the
  command leaves running goes on until the turn ends, with descendant groups tracked and swept on
  timeout or turn end; a caller that leaves before its command ends stops its process tree. Claude
  Code runs with `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, and its ACP session options carry deny
  rules for all file tools (`Read`, `Edit`, `MultiEdit`, `Write`, `Glob`, `Grep`, `NotebookEdit`)
  over the login, session-home, account, runner and `/proc` folders (including resolved variants).
- Antigravity finds `bash`, `zsh`, `sh` and `git` on its PATH, where `durin.harness.programs` lies
  first: each invokes `computer.shell` directly without shell `eval`, using wrapper variables
  stripped before any child runs. Fenced turns pass `--sandbox`, repeatable `--add-dir` for the
  fence's allowed directories, and a session-local `settings.json` copy with
  `allowNonWorkspaceAccess = false` (never mutating `~/.gemini`), in a folder of links to its login's
  files; one it renews there by a rename goes back to its login's folder as the turn ends, unless a
  newer one is there (`harnesses._return_logins`). The folder of its home whose files it would run
  by itself, which its facts name (`empty`), is empty in its room.
- All three harnesses share one `RoomContract` (`harnesses.tools` / `apply_contract`), which keeps
  the command room's `PATH` reconciled with permitted system and `sandbox-reads` folders from the
  harness's `PATH`, enforces `session/request_permission` paths in `acp_client`, and checks
  `Lab.sandbox_required` on every turn so public boards never run unsandboxed. A run that requires
  it has no `sandbox-reads` folder in its agents' sandboxes either.

The limit on memory (`resources.keep`) counts what both sandboxes hold. Codex's server is spared
as its harness is, and each command it runs has a group of its own. Each command of Claude Code's
is a group of its own too, counted until the last of it ends, and on Linux so is what leaves its
group.

[Security](SECURITY.md) describes what each sandbox allows and the limits of those settings.

## A computer asked from afar

On the relay's second wire a person's computer is asked, beside its runs' sessions, for what is no
run's (`durin.rosadelmar.relay.CONTROL`), which its host acts on (`durin.computer.host._Control`)
and answers as it goes, every text masked as what leaves the computer is:

- **A harness signed in with no screen** (`sign_in`): `harnesses.sign_in_headless` signs it in as
  `--sign-in` does, but each program that opens a link is one in a folder first on its PATH that
  opens nothing and says the link; what it prints is said a line at a time, a device's code beside
  the link it is entered at; and a way of its terminal's runs the harness's own command alone,
  with pipes and no terminal, given the lines its person pastes (`sign_in_input`). The harness is
  told that there is no browser here (`NO_BROWSER`), and may ask its client to have its person open
  a link (ACP's `elicitation/create`), which is said the same way. Where one of its ways needs a
  browser here and another takes a device's code in its place (`harnesses.unattended`), the page
  offers the second alone, and the first, asked for, is signed in by it. One sign-in of
  each login runs at a time. A new named account requires `add: true` and a fresh folder. It
  becomes available after sign-in succeeds. Existing and retained logins keep their folders.
  The command says the same with no relay: `rosadelmar computer
  harness sign-in WORD WAY --headless`, a JSON line an event.
- **A thread's turn** (`thread_turn`, `durin.session.threads`): a message to an agent of an added
  harness, outside any run, run as a lab's turn is (our ACP client around its command, its facts,
  a home that shows its login alone, the sandbox), in a folder of the thread's own under the
  host's root, which keeps its sessions so that a later turn goes on with one, and working in a
  folder of its person's home the turn names, or the thread's own, its commands' network open. It
  says the agent's words and
  tools as they come and its session and usage at its end, goes on on another account as one's
  plan's limit is met, and stops as it is cancelled (`thread_cancel`). One turn of each thread
  runs at a time.
- **All it looks at by itself, now** (`recheck`): each harness started again, its plan's limits
  read, and a newer release asked for, one set aside here too, as `rosadelmar update` does. What it
  finds goes up in the computer's word. A release is still laid only where a key Durin carries
  signed it and its person has not turned updates off, and tried only once no agent is mid-turn.

## A host can be given a wall

Durin ships no wall. On a person's computer an agent runs as its person's own process, in its
folder and in no container. Where Durin makes its sandbox (`durin.computer.sandbox`: the Mac's
own, and Linux's bubblewrap and Landlock), that holds what the agent reads, writes and speaks to;
elsewhere nothing of Durin's is around it. A run
may instead send a session *walled* (`session_program.Lab.walled`): its agent must run inside a
container its host is given, as Rosadelmar's own machines give theirs. The host is given one as a
command, `durin host --wall COMMAND` (one string, split as a shell splits it); a host given none
rests a walled agent and says why. What a wall is given and must do is the docstring of
`durin.session.session_program.walled`:

- **How it is started.** For each turn the host runs `COMMAND SESSION -- PROGRAM...` where it
  would have run the harness's own command `PROGRAM...`: in the agent's folder, with the harness's
  environment alone and its stdin, stdout and stderr, tied to the host and stopped as any turn is.
  `SESSION` is the session's folder.
- **What the host writes first.** Two files in `SESSION`, the turn's alone. `.session.json`
  (`DOCUMENT`) is the session's document as this host runs it: the agent's grants, its network,
  its memory and its CPU. `.wall.json` (`WALL`) is what the host's own side of the turn needs
  inside the wall, every path absolute and none of the agent's grants: `readable`, what the turn
  reads (Durin's installation and its Python, the harness's installation, the session's input
  files and the configuration of its shell's commands); `writable`, what it writes (the agent's
  folder, the harness's home in the session, a home shared with the computer's other sessions where
  there is one, and the temporary folder); `work`, the agent's folder, where the program runs, and
  `tmp`, its temporary folder, which is the program's `/tmp`; `model`, the address the harness
  calls its model at; `hosts`, each `host:port` its login refreshes at; `report`, where the wall
  writes what its room used as it ends; `scope`, where it names the room's holder, its process and
  its unit, while the turn runs; and `unstarted`, a file the host removes before each turn.
- **What the wall must do.** End with the program's exit code where it started it. Where it did
  not start it, write why in the `unstarted` file (`UNSTARTED`): a turn whose wall wrote it never
  started, whatever its code. Told to stop (SIGTERM), give the program the grace the host gives any
  program it stops (`isolation.GRACE_SECONDS`), then stop its room and end within `ROOM_SECONDS`
  more, after which the host kills it. Where the document grants the agent a network, serve it as
  an HTTP proxy inside the wall at `PROXY`, which the agent's environment names
  (`proxy_environment`). `durin.session.doors.Doors` are the outer ends of such a wall's doors, to
  the model and to the proxy, and `durin.session.door` the inner ones.

## Releases and updates

A release is a tar of each platform (`release/build.py`), holding its own Python with this tree's
wheel and the libraries `uv.lock` holds, named by its SHA-256, built on GitHub's runners from a tag
and attested to it (`.github/workflows/release.yml`), and signed with Ed25519 (`release/sign.py`)
under a key `durin.rosadelmar.release.KEYS` holds. `install.sh` lays the release the site names,
checked by its SHA-256. The service lays a newer release only where a key it carries signed it
(`durin.rosadelmar.update`), tries it once no session is mid-turn, and keeps it once it has
connected and its doctor gets as far as before; else it sets it aside.
