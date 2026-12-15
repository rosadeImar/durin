#!/bin/sh
# Install Durin, the part of Rosadelmar on your computer: the command you type, rosadelmar, and
# the service that lets your own harness (Codex, Claude Code, Cursor, OpenCode, Hermes, or any
# program that speaks the Agent Client Protocol) work as the agents of your runs. Into your home,
# with no root, on a Mac on Apple silicon or on Linux on x86-64 or ARM64. This file is Durin's own,
# attached to each of its releases, and the website serves it at its origin (/install.sh):
#
#     curl -fsSL https://app.rosadelmar.com/install.sh | sh
#
# It asks the website for the release this computer takes (a plain line, `VERSION URL SHA256`, read
# by nothing but sh; from 2.0.0 the URL is a file of the release on GitHub), downloads it, checks
# it is the one named by its SHA-256, and runs the laid release's setup, `rosadelmar computer
# setup`, which pairs the computer, turns its service on and adds rosadelmar to the agents
# installed here. A computer with no key pairs by its person's one approval in a browser, at the
# link setup prints; one paired already keeps its key (~/.config/durin/computer-key), which the
# release is asked by, and its pairing, unless the website does not take that key, which is then
# set aside beside itself and the computer pairs afresh. So the same line installs, sets up, and
# puts right a Durin too old for the relay: the release it lays is checked by the SHA-256 the
# website names, whatever key signed it, where Durin's own update lays only a release signed by a
# key it carries.
#
# For 2.0.0 alone, a computer set up before it (rosa-local, 1.x) is moved, once the release that
# replaces it is downloaded and checked, before it is laid: its own `rosadelmar uninstall` turns its
# service off, revokes its key and removes its release. No key is carried over: the computer then
# pairs again, by one approval.
#
# With --setup CODE, the setup code the website shows a signed-in person in its own line, the code
# pairs the computer with no approval. With --url and --sha256 it lays the release they name and
# stops there. --update, which older lines say, is the line itself.
#
# It extracts the release in a folder of its own inside ~/.local/share/durin and runs the release's
# own Python to lay itself there (`python -m durin.rosadelmar.release --lay`): each version in its
# own folder, `current` linking the one this computer runs, and each command linked from
# ~/.local/bin through it, which it puts on the PATH of each terminal opened from then on where it
# is not on its own, by a line of the shell's startup file (~/.zshrc, or ~/.bashrc on Linux) that
# `rosadelmar uninstall` removes.
#
# The website is https://app.rosadelmar.com unless --site or ROSADELMAR_SITE names another (a
# staging page), which its setup is given too. The body is one function called on the last line,
# so a download cut off part-way runs nothing.
set -eu

durin_install() {
  url='' sha='' code='' laid_only='' site=${ROSADELMAR_SITE:-https://app.rosadelmar.com}
  while [ $# -gt 0 ]; do
    case "$1" in
      --url) url=$2; shift 2 ;;
      --sha256) sha=$2; shift 2 ;;
      --setup) code=$2; shift 2 ;;
      --update) shift ;;
      --site) site=$2; shift 2 ;;
      *) echo "install: $1 is no option of this script: it takes --setup CODE, or --url and --sha256, or none" >&2; exit 2 ;;
    esac
  done
  site=${site%/}
  if [ -n "$url$sha" ]; then
    if [ -z "$url" ] || [ -z "$sha" ] || [ -n "$code" ]; then
      echo "install: give --url and --sha256 together, and not with --setup" >&2
      exit 2
    fi
    laid_only=1
  elif [ -n "$code" ]; then
    case "$code" in
      "" | *[!A-Za-z0-9_-]*) echo "install: $code is no setup code: copy the line again from $site/computer" >&2; exit 2 ;;
    esac
  fi
  keyed="$HOME/.config/durin/computer-key"
  case "$(uname -s) $(uname -m)" in
    "Darwin arm64") platform=mac ;;
    "Linux x86_64") platform=linux-amd64 ;;
    "Linux aarch64") platform=linux-arm64 ;;
    *) echo "install: no release of rosadelmar is built for $(uname -s) $(uname -m): ask for one at $site/settings/connections, Another computer?" >&2; exit 3 ;;
  esac
  if command -v sha256sum > /dev/null; then hash="sha256sum"; else hash="shasum -a 256"; fi

  share="$HOME/.local/share/durin"
  mkdir -p "$share"
  incoming=$(mktemp -d "$share/.incoming-XXXXXX")
  trap 'rm -rf "$incoming"' EXIT
  if [ -n "$code" ]; then
    asked="$site/api/v1/computers/setup/$code?platform=$platform&format=text"
    if ! status=$(curl -sSL -o "$incoming/release.txt" -w '%{http_code}' "$asked"); then
      echo "install: $site is out of reach: try the line again" >&2
      exit 5
    fi
    case "$status" in
      200) ;;
      404) echo "install: $site knows no setup code $code: copy a fresh line from $site/computer" >&2; exit 6 ;;
      410) echo "install: the setup code $code is spent or has expired: copy a fresh line from $site/computer (where rosadelmar is installed already, run \`rosadelmar computer setup\`)" >&2; exit 6 ;;
      *) echo "install: $site answered $status for the setup code: try the line again" >&2; exit 5 ;;
    esac
    read -r version url sha < "$incoming/release.txt"
    echo "install: rosadelmar $version for $platform"
  elif [ -z "$url" ]; then
    # The key, where this computer keeps one, goes in a header read from a file of this folder, which
    # only this user may enter, so that no other user sees it in curl's arguments; `read` and
    # `printf` are the shell's own. A computer with none asks as anyone may.
    : > "$incoming/authorization"
    if [ -r "$keyed" ]; then
      read -r key < "$keyed"
      printf 'Authorization: Bearer %s\n' "$key" > "$incoming/authorization"
    fi
    asked="$site/api/v1/computers/releases?platform=$platform&format=text"
    # A key the site does not take (401: one a durin before 1.5.0 kept here, or one revoked) is set
    # aside beside itself, and the computer asks again as one with none, which its setup pairs.
    while :; do
      if ! status=$(curl -sSL -H "@$incoming/authorization" -o "$incoming/release.txt" -w '%{http_code}' "$asked"); then
        echo "install: $site is out of reach: try the line again" >&2
        exit 5
      fi
      if [ "$status" != 401 ] || [ ! -s "$incoming/authorization" ]; then break; fi
      mv "$keyed" "$keyed.refused"
      : > "$incoming/authorization"
      echo "install: $site does not take the key this computer kept, so it is set aside as $keyed.refused and this computer pairs afresh" >&2
    done
    case "$status" in
      200) ;;
      401 | 403) echo "install: $site refuses this computer's key (revoked, or its person is in no team now): remove $keyed and run this line again, which pairs it afresh" >&2; exit 6 ;;
      409) echo "install: $site names no release of rosadelmar for $platform yet: try the line again later" >&2; exit 6 ;;
      *) echo "install: $site answered $status for this computer's release: try the line again" >&2; exit 5 ;;
    esac
    read -r version url sha < "$incoming/release.txt"
    echo "install: rosadelmar $version for $platform"
  fi
  if ! curl -fsSL -o "$incoming/release.tar.gz" "$url"; then
    echo "install: the release did not come whole from $url: nothing is installed; try the line again" >&2
    exit 5
  fi
  got=$($hash "$incoming/release.tar.gz" | cut -d ' ' -f 1)
  if [ "$got" != "$sha" ]; then
    echo "install: what came from $url is $got, not the release named $sha: nothing is installed; try the line again" >&2
    exit 4
  fi
  tar -xzf "$incoming/release.tar.gz" -C "$incoming"
  # For 2.0.0 alone (the header): a computer set up before it is moved, once the release that
  # replaces it is here, checked and extracted, and before it is laid. These lines go in 2.0.1.
  old="$HOME/.local/share/rosa-local/current/bin/rosadelmar"
  if [ -x "$old" ] && [ -x "$incoming/durin/python/bin/python3" ]; then
    echo "install: removing the rosadelmar of before 2.0.0 first"
    ROSADELMAR_SITE=$site "$old" uninstall < /dev/null || true
  fi
  # The person's command: rosadelmar, whose `computer` verbs are durin's, which the lay puts on
  # their PATH where it is not, by a line of their shell's startup file.
  "$incoming/durin/python/bin/python3" -I -m durin.rosadelmar.release --lay
  [ -z "$laid_only" ] || return 0
  # Setup reads nothing of stdin, which under `curl | sh` is this script: a pairing that needs its
  # person prints the link they approve at, and a sign-in that needs them reads their terminal
  # itself. On a computer that keeps its key it pairs nothing.
  if [ -n "$code" ]; then set -- --code "$code"; else set --; fi
  if ROSADELMAR_SITE=$site "$share/current/bin/rosadelmar" computer setup "$@" < /dev/null; then
    return 0
  else
    ended=$?
  fi
  echo "install: rosadelmar is installed, but this computer is not ready yet (setup ended $ended): do what it says above, then run \`rosadelmar computer setup\` again to finish${code:+ (not this line: its setup code may be spent)}" >&2
  exit "$ended"
}

durin_install "$@"
