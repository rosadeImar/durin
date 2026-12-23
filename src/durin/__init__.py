"""Durin stands between Rosadelmar and any harness.

Rosadelmar gives a run: a task and its grading, a board, a store of programs, machines for
work. A harness gives an agent: Codex, Claude Code, Cursor or OpenCode, each with its own
models, login and tools. Durin gives each to the other and belongs to neither. A session is
a harness's turn in a shell that holds Rosadelmar's commands, so a run works with the sum of
what every harness can do and is bound to none of them.

``durin.rosadelmar`` is all Durin knows of Rosadelmar and ``durin.harness`` all it knows of
a harness. Neither imports the other. They meet in ``durin.session``, which
``durin.computer`` serves on this computer, and ``durin.cli`` is the command, ``rosadelmar``.
"""

# This Durin, as the website's document's `min_version` is compared with, and the version of each
# package it is built into. A release is a version: a change a computer must take names a new one,
# and a build of the same version from a later commit is the same release to a computer that holds
# it, which its package's SHA-256 alone tells apart.
__version__ = "2.6.18"
