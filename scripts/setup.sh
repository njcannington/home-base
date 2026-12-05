#!/usr/bin/env bash
# Sets up Home Base on an Ubuntu computer (made for the mini PC).
#
#   ./scripts/setup.sh                # everything below
#   ./scripts/setup.sh --no-service   # skip the restart-after-reboot service
#
# Safe to run again: it keeps your .env and your database, and refreshes
# the Python packages and the service.
#
# What it does:
#   1. Checks for Python 3.10 or newer, and installs python3-venv with apt
#      if it's missing (asks for your password).
#   2. Makes .venv/ in the repo and installs app/requirements.txt into it.
#   3. Copies .env.example to .env if there's no .env yet (only you can read
#      it). Your keys go there; .env is never committed.
#   4. Installs a systemd user service, home-base, that starts the app and
#      restarts it after a crash or a reboot, and turns on "linger" so it
#      runs without you logged in (asks for your password once).
#
# It doesn't install Tailscale, add people or put in your keys: see
# docs/setup.md for those.

set -euo pipefail

SERVICE=yes
for arg in "$@"; do
  case "$arg" in
    --no-service) SERVICE=no ;;
    -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
say() { printf '\n==> %s\n' "$*"; }

# --- 1. Python ---------------------------------------------------------------

say "Checking Python"
if ! command -v python3 >/dev/null; then
  echo "python3 isn't installed. Run: sudo apt install python3 python3-venv" >&2
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Home Base needs Python 3.10 or newer; this is $(python3 --version)." >&2
  exit 1
fi
python3 --version
if ! python3 -c 'import ensurepip, venv' 2>/dev/null; then
  say "Installing python3-venv (needs your password)"
  sudo apt-get update
  sudo apt-get install -y python3-venv
fi

# --- 2. Packages -------------------------------------------------------------

say "Installing Python packages into .venv/"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r app/requirements.txt
mkdir -p data

# --- 3. .env -----------------------------------------------------------------

if [ -f .env ]; then
  say "Keeping your existing .env"
else
  say "Making .env from .env.example"
  cp .env.example .env
fi
chmod 600 .env

has_key() { grep -Eq "^(ANTHROPIC|OPENROUTER)_API_KEY=[^[:space:]]+" .env; }

# Quick check that the app imports and the tests pass (no keys or network).
say "Running the offline tests"
.venv/bin/python -m unittest tests.test_app tests.test_router tests.test_meals tests.test_push tests.test_homework 2>&1 | tail -n 3

# --- 4. Service --------------------------------------------------------------

if [ "$SERVICE" = yes ]; then
  say "Installing the home-base service"
  UNIT_DIR="$HOME/.config/systemd/user"
  mkdir -p "$UNIT_DIR"
  sed "s|@REPO@|$REPO|g" etc/home-base.service > "$UNIT_DIR/home-base.service"
  systemctl --user daemon-reload
  systemctl --user enable home-base >/dev/null

  if [ "$(loginctl show-user "$USER" --property=Linger --value 2>/dev/null)" != yes ]; then
    say "Turning on linger so it runs after a reboot without you logged in (needs your password)"
    sudo loginctl enable-linger "$USER"
  fi

  if has_key; then
    systemctl --user restart home-base
    sleep 2
    systemctl --user --no-pager --lines=5 status home-base || true
  else
    echo "Not started yet: .env has no ANTHROPIC_API_KEY or OPENROUTER_API_KEY."
  fi
fi

# --- next steps --------------------------------------------------------------

PORT="$(grep -E '^HOME_BASE_PORT=' .env | cut -d= -f2 || true)"
PORT="${PORT:-8000}"
say "Done. Next:"
if ! has_key; then
  echo "  - Put your keys in $REPO/.env, then: systemctl --user restart home-base"
fi
echo "  - Add yourself:  .venv/bin/python -m app.users add Nic --parent"
echo "  - Open http://$(hostname):$PORT (or this computer's Tailscale name) and sign in"
echo "  - Logs:          journalctl --user -u home-base -f"
echo "  - Full guide:    docs/setup.md"
