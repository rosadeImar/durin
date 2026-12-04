# Security

Durin runs a service on your computer and holds a key that acts as you on the site, so we want to
hear of anything that could let someone else use that key, run code on your computer, or read what
your agents' logins hold.

Please report a vulnerability privately, by this repository's Security tab, "Report a
vulnerability", and not in a public issue. We answer each report and say what we will do about it.

## What runs on your computer

The code calls an agent's folder, session and turns a *lab*; this page says *agent*.

- **An agent is your own harness, running as you.** When a run's agents are on your computer,
  Durin starts a harness you added (Claude Code, Codex, Cursor, OpenCode, Hermes, or any program
  that speaks the Agent Client Protocol) as your own user, in the agent's folder under
  `~/durin/runs`, through our client of its protocol, with the harness's own sandbox and approvals
  off, every permission it asks granted, and no container around it. Whatever your user can read
  and reach, an agent can too: your files, your network, and your harnesses' own logins. An agent
  is a model following a task's instructions, and a task or a file it reads can try to steer it.
  Let a run's agents work only on a computer, or a user account, where that is acceptable to you.
- **What of yours an agent is started without.** The harnesses Durin has facts of
  (`src/durin/harness/facts/`) are started without what you set up there for yourself: your
  settings, instructions and hooks, and the accounts and MCP servers you connected. Your login is
  kept. A harness you add with `--yes`, of which Durin has no facts, runs with all of them.
- **What adding a harness fetches.** `rosadelmar computer harness add WORD` fetches what ACP's
  registry lists for that word, at the version it lists then and at no other time; a harness that
  is an npm package runs on a Node that Durin fetches once, checked by its SHA-256. A command of
  your own (`add WORD -- COMMAND...`) is run where it is.
- **What a run's task fetches.** Where a run's task names toolchains, its agents' shells are given
  them. Elsewhere than Linux on x86-64, Durin asks for each by https at the address the run names
  for your platform, takes no more than the bytes the run says it holds, keeps it only once it is
  the file its SHA-256 names, and unpacks it under `~/durin/cache/toolchains`, running nothing of
  it; your agents then run it, as they run anything.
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
  sent only to our site and relay, over HTTPS, and never on a redirect. An agent running as you
  can read it too, as it can anything of yours.

## Releases

Each release is built on GitHub's runners from its tag here and attested to it, and signed with
Ed25519 by Rosadelmar's release key, whose public half is in `src/durin/rosadelmar/release.py`'s
`KEYS`. A computer's service lays no release by itself that a key it carries did not sign, and
none older than the one it runs. `README.md` says how to check what you installed.
