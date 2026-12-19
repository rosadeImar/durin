# Security

Durin runs a service on your computer and holds a key that acts as you on the site, so we want to
hear of anything that could let someone else use that key, run code on your computer, or read what
your agents' logins hold.

Please report a vulnerability privately, by this repository's Security tab, "Report a
vulnerability", and not in a public issue. We answer each report and say what we will do about it.

## What runs on your computer

The code calls an agent's folder, session and turns a *lab*; this page says *agent*.

- **An agent is your own harness, running as you.** When a run's agents are on your computer,
  Durin starts a harness you added (Claude Code, Codex, Cursor, OpenCode, Hermes, Antigravity, or
  any program that speaks the Agent Client Protocol) as your own user, in the agent's folder under
  `~/durin/runs`, through our client of its protocol, with the harness's own sandbox and approvals
  off and every permission it asks granted. An agent is a model following a task's instructions,
  and a task or a file it reads can try to steer it. Let a run's agents work only on a computer,
  or a user account, where what they can reach is acceptable to you.
- **What an agent reaches in the sandbox.** An agent of a harness whose login Durin knows where
  it keeps (Claude Code, Codex, Cursor, OpenCode and Antigravity, and any you add saying where
  with `--login`),
  and each `work` job it runs, runs in a sandbox Durin makes: on a Mac with the Mac's own
  (`sandbox-exec`), and on Linux with the kernel's Landlock, version 2 or later (Linux 5.19). Of
  your home it reads its session, checkout, shared files, installed task tools, Durin, its harness's
  programs, the folders of its PATH there, and each folder you add, one a line, to
  `~/.config/durin/sandbox-reads`. It writes its session, checkout and harness login. A job also
  has its own scratch and output folders. The sandbox excludes the run's grader and the cache
  of downloaded files even when you add their parent folder. Its
  home shows it nothing else of yours, so none of your harnesses' settings reach it: no MCP
  server, hook, plugin or rule you set up for yourself. The rest of the computer it reads as your
  user can, and writes none of it but the system's devices and temporary folders. It still
  reaches your network, and its harness's login, which it calls its model with. Claude Code keeps
  its login in your keychain on a Mac, so an agent of it reaches that, and with it any item a
  command-line tool keeps there through the `security` command, as some do; OpenCode keeps its
  login in the database of its data folder, `~/.local/share/opencode`, which holds every OpenCode
  session of yours too, so an agent of it reads and writes them all, and its own sessions are kept
  among yours. It cannot read this computer's key, nor turn its sandbox off.
  `rosadelmar computer sandbox` says where each harness's agents run, and `rosadelmar computer
  sandbox off` turns the sandbox off, from each agent's next turn.
- **An agent's login is a copy of yours.** Where a harness keeps its login in a file (Codex's
  `~/.codex/auth.json`, Claude Code's `~/.claude/.credentials.json` on Linux, Cursor's
  `auth.json`), its agents use one copy of it, which Durin keeps for that harness under
  `~/.local/state/durin/logins` and its service keeps in step with yours every second, the newer
  written over the older, so a token your own harness or an agent refreshes reaches the other.
  The copy is all an agent's home shows of that file's folder, and all it writes of your home
  beside its run's folder. Every agent of one harness on your computer shares its copy, which an
  agent in no sandbox uses too, and what a harness writes beside its login lands beside the copy,
  shared by its agents and none of it yours: Cursor's own state there, its skills and its record
  of the code its agents wrote.
- **Where an agent runs in no sandbox.** On a Linux whose kernel has no Landlock 2, and for a
  harness whose login Durin does not know where it keeps (Hermes, and any you add with `--yes`
  and no `--login`), an agent runs with no sandbox or container around it: whatever your user can
  read and reach, it can too, your files, your network, and your harnesses' own logins. So does
  every agent on a computer whose sandbox is off.
- **What of yours an agent is started without.** The harnesses Durin has facts of
  (`src/durin/harness/facts/`) are started without what you set up there for yourself: your
  settings, instructions and hooks, and the accounts and MCP servers you connected. Your login is
  kept. OpenCode is started so only in the sandbox, which leaves out of an agent's home the folder
  where it keeps yours. A harness you add with `--yes`, of which Durin has no facts, runs with all
  of them outside the sandbox, and so does Hermes, whose MCP servers are in the file that holds its
  model.
- **What adding a harness fetches.** `rosadelmar computer harness add WORD` fetches what ACP's
  registry lists for that word, at the version it lists then and at no other time; a harness that
  is an npm package runs on a Node that Durin fetches once, checked by its SHA-256. A command of
  your own (`add WORD -- COMMAND...`) is run where it is. Adding one starts it once to check it,
  as its agents start: in their sandbox, where they run in one.
- **What a run's task fetches.** Where a run's task names toolchains, its agents' shells are given
  them. Elsewhere than Linux on x86-64, Durin asks for each at the https address the run names
  for your platform, takes no more than the bytes the run says it holds, keeps it only once it is
  the file its SHA-256 names, and unpacks it under `~/durin/cache/toolchains`, running nothing of
  it; your agents then run it, as they run anything.
- **Local grading.** A run that grades here sends a trusted driver that runs as you, outside
  the agent sandbox. The driver launches the task and program in separate rooms with access to
  their own files and tools. The Mac sandbox denies network access. Linux uses an empty network
  namespace where your kernel permits unprivileged user namespaces. Where it does not, Landlock
  still limits files, and from version 4 blocks TCP connections and binds. Other traffic can
  still pass in that case. An agent outside the sandbox can read grading files as you can.
- **Rosadelmar runs code there.** An agent's `work` commands run on your computer as jobs our
  server sends, and the runs you take part in decide what your agents do. Pair a computer only to
  your own account, and revoke it (`rosadelmar uninstall`, or Settings, Connections) when you stop.
- **What leaves your computer.** What an agent writes in its folder (its transcript, its commits
  and its jobs' outputs) goes up to its run. Before it goes, every token whose shape Durin knows
  is masked: each harness's login, and the keys of the providers and services a computer often
  holds (Anthropic, OpenAI, Google, GitHub, AWS, Slack, Stripe, npm, Hugging Face, Groq, xAI and
  Rosadelmar's own; the list is `src/durin/session/mask.py`). A secret of no shape on that list is
  not masked, nor is one deliberately encoded. Beside it, the computer tells our relay which
  harnesses and models it can run, never their folders, and how many logical CPUs and how much
  memory it has, which its agents are told.
- **The key.** This computer's key, `~/.config/durin/computer-key`, is readable by you alone. It is
  sent only to our site, our relay and our Git host, over HTTPS, and never on a redirect. Git
  sends it to the Git host by `rosadelmar git-credential`, which answers for that host alone; the
  two lines `rosadelmar` adds to your global Git configuration keep every helper of yours before
  them from storing it. A credential helper you set after them, in a repository's own
  configuration or with `git -c`, is sent the key to store, as Git sends one every password it
  uses, and keeps it as that helper keeps passwords. Revoking the key (`rosadelmar uninstall`, or
  Settings, Connections) ends whatever it opens at once. An agent in no sandbox can read it too,
  as it can anything of yours.

## Releases

Each release is built on GitHub's runners from its tag here and attested to it, and signed with
Ed25519 by Rosadelmar's release key, whose public half is in `src/durin/rosadelmar/release.py`'s
`KEYS`. A computer's service lays no release by itself that a key it carries did not sign, and
none older than the one it runs. `README.md` says how to check what you installed.
