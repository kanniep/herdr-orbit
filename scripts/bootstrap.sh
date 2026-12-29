#!/usr/bin/env bash
# Install or update Orbit with a one-liner:
#   curl -fsSL https://raw.githubusercontent.com/kanniep/herdr-orbit/main/scripts/bootstrap.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/kanniep/herdr-orbit/main/scripts/bootstrap.sh | bash -s -- --with-sawtooth
#
# Environment variables:
#   ORBIT_REPO  Git repository URL (default: https://github.com/kanniep/herdr-orbit.git)
#   ORBIT_DIR   Local clone directory (default: $HOME/.local/share/herdr-orbit)
#   ORBIT_REF   Optional branch or tag to install or update to
set -euo pipefail

die() {
  echo "Orbit bootstrap: $*" >&2
  exit 1
}

main() {
  local repo="${ORBIT_REPO:-https://github.com/kanniep/herdr-orbit.git}"
  local dir="${ORBIT_DIR:-$HOME/.local/share/herdr-orbit}"
  local ref="${ORBIT_REF:-}"

  command -v git >/dev/null 2>&1 || die "git is required (Git 2.31 or newer)."

  case "$dir" in
    /*) ;;
    *) dir="$PWD/$dir" ;;
  esac

  if [ ! -e "$dir" ]; then
    mkdir -p "$(dirname "$dir")"
    if [ -n "$ref" ]; then
      git clone --branch "$ref" -- "$repo" "$dir"
    else
      git clone -- "$repo" "$dir"
    fi
  else
    [ -d "$dir" ] || die "$dir exists and is not a directory."
    [ -e "$dir/.git" ] && [ "$(git -C "$dir" rev-parse --is-inside-work-tree 2>/dev/null || true)" = "true" ] \
      || die "$dir exists and is not a Git clone."
    git -C "$dir" diff --quiet && git -C "$dir" diff --cached --quiet \
      || die "Uncommitted changes to tracked files in $dir. Commit or stash them first."

    ORBIT_NO_AUTO_UPDATE=1 DIRECTOR_NO_AUTO_UPDATE=1 git -C "$dir" fetch --tags origin
    if [ -n "$ref" ]; then
      if git -C "$dir" show-ref --verify --quiet "refs/remotes/origin/$ref"; then
        if [ "$(git -C "$dir" branch --show-current)" != "$ref" ]; then
          ORBIT_NO_AUTO_UPDATE=1 DIRECTOR_NO_AUTO_UPDATE=1 git -C "$dir" checkout "$ref" --
        fi
        ORBIT_NO_AUTO_UPDATE=1 DIRECTOR_NO_AUTO_UPDATE=1 git -C "$dir" merge --ff-only "origin/$ref"
      elif git -C "$dir" show-ref --verify --quiet "refs/tags/$ref"; then
        ORBIT_NO_AUTO_UPDATE=1 DIRECTOR_NO_AUTO_UPDATE=1 git -C "$dir" checkout --detach "refs/tags/$ref"
      else
        die "Ref not found on origin: $ref"
      fi
    else
      [ -n "$(git -C "$dir" branch --show-current)" ] \
        || die "Detached HEAD in $dir. Set ORBIT_REF or check out a branch before updating."
      ORBIT_NO_AUTO_UPDATE=1 DIRECTOR_NO_AUTO_UPDATE=1 git -C "$dir" pull --ff-only
    fi
  fi

  [ -f "$dir/install.sh" ] || die "Missing $dir/install.sh"
  exec "$dir/install.sh" "$@"
}

main "$@"
