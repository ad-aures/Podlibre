#!/usr/bin/env bash
# Verify a built Podlibre binary.
#
# Checks what only goes wrong in a packaged build: the entry point, the bundled
# data, the plugin host (which is the executable re-running itself), and that
# user state goes to the per-user directory and survives a restart rather than
# being written beside the executable, where a one-file build deletes it on exit.
#
#   bash tools/verify-binary.sh [path to binary]
#
# Exits non-zero if anything failed, so CI can call it after the build.
set -u

BINARY="${1:-dist/podlibre}"
BINARY="$(realpath "$BINARY")"
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export QT_QPA_PLATFORM=offscreen
# Where the application keeps its own state. Qt asks the platform, so each one
# answers differently -- XDG on Linux, APPDATA on Windows -- and the check
# below looks in whichever of them this run is using.
export XDG_DATA_HOME="$WORK/state"
export APPDATA="$WORK/state"
export HOME="${HOME:-$WORK}"

# How long a windowed run is given before it is stopped. The window never
# closes by itself, so each run lasts exactly this long and must cover startup.
# A one-file build on macOS spends about 14 s of every launch while the system
# checks the libraries it has just unpacked; 12 s stops it before it starts.
if [ "$(uname)" = "Darwin" ]; then LIMIT=45; else LIMIT=12; fi

run_for() {  # run_for <seconds> <command...>
  # macOS has no timeout(1). perl's alarm does the same job and ships with it.
  if command -v timeout >/dev/null; then
    timeout "$@"
  else
    perl -e 'alarm shift; exec @ARGV or die "$ARGV[0]: $!\n"' "$@"
  fi
}

pass=0; fail=0
check() {  # check <description> <0-for-ok>
  if [ "$2" = "0" ]; then
    printf '  \033[32mok\033[0m    %s\n' "$1"; pass=$((pass+1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$1"; fail=$((fail+1))
  fi
}
quiet() {  # quiet <file> -- true when it holds no sign of trouble
  # "cannot open" catches a bundled file that arrived as a directory, which is
  # what naming a single file as its own destination produces. Qt complains and
  # carries on, so without this the run looks clean and the icon is missing.
  # "command not found" catches a run that never started: its output is only
  # the shell's complaint, which otherwise passes every check below.
  ! grep -qiE "traceback|importerror|no such file|modulenotfound|cannot open|qt\.svg|command not found" "$1"
}

echo "Verifying $BINARY"
echo "  state: $WORK/state"
echo

# -- 1. it starts at all -----------------------------------------------------
"$BINARY" --help >"$WORK/help.txt" 2>&1
grep -q "show folder" "$WORK/help.txt"; check "--help works (the entry point imports)" $?
quiet "$WORK/help.txt"; check "no import error on startup" $?

# -- 2. the plugin host: the executable re-running itself --------------------
for plugin in "$PROJECT"/plugins/*/; do
  [ -f "$plugin/plugin.toml" ] || continue
  name="$(basename "$plugin")"
  printf '{"id":1,"method":"load","params":{}}\n' \
    | run_for 60 "$BINARY" --plugin-host "$plugin" 2>/dev/null | head -1 >"$WORK/host.txt"
  grep -q '"result"' "$WORK/host.txt"; check "the plugin host loads $name" $?
done

# -- 3. the data it reads at startup was bundled -----------------------------
for language in en fr de nl it es; do
  run_for "$LIMIT" "$BINARY" --language "$language" >"$WORK/lang.txt" 2>&1
  quiet "$WORK/lang.txt"; check "starts in $language (catalogue found)" $?
done
run_for "$LIMIT" "$BINARY" >"$WORK/icon.txt" 2>&1
quiet "$WORK/icon.txt"; check "the window icon loads from the bundle" $?

for theme in light dark; do
  run_for "$LIMIT" "$BINARY" --theme "$theme" >"$WORK/theme.txt" 2>&1
  quiet "$WORK/theme.txt"; check "starts with the $theme theme (theme found)" $?
done

# -- 4. a show opens, and is remembered across a restart ---------------------
# A show is an ordinary folder, so any Podlibre can make the one this opens.
SHOW="$WORK/Ondes Courtes"
PYTHON="${PYTHON:-$PROJECT/env/bin/python}"
[ -x "$PYTHON" ] || PYTHON=python3
cat > "$WORK/make_show.py" <<'ENDOFPYTHON'
import sys
from podlibre.show import Show
show = Show.create(sys.argv[1], "Ondes Courtes")
show.add_episode("Le son du silence")
show.close()
ENDOFPYTHON
# PYTHONPATH, not cwd: Python puts the script's own directory on sys.path, and
# this script lives in a temporary folder.
PYTHONPATH="$PROJECT" "$PYTHON" "$WORK/make_show.py" "$SHOW" >"$WORK/make.txt" 2>&1
[ -s "$WORK/make.txt" ] && sed 's/^/        /' "$WORK/make.txt"
[ -d "$SHOW" ]; check "a show to open was prepared" $?

run_for "$LIMIT" "$BINARY" "$SHOW" >"$WORK/open.txt" 2>&1
quiet "$WORK/open.txt"; check "opens a show without error" $?

library="$(find "$WORK/state" "$HOME/Library/Application Support" \
             -name 'library.json' 2>/dev/null | head -1)"
[ -n "$library" ]; check "the library is written under the per-user state directory" $?
if [ -n "$library" ]; then
  grep -q "Ondes Courtes" "$library"; check "the show was recorded in it" $?
fi

run_for "$LIMIT" "$BINARY" >"$WORK/restart.txt" 2>&1          # the restart, no arguments
quiet "$WORK/restart.txt"; check "restarts without error" $?
if [ -n "$library" ]; then
  grep -q "Ondes Courtes" "$library"; check "the show survived the restart" $?
fi

# -- 5. nothing writable beside the executable -------------------------------
# The mistake this catches is invisible from source and destroys a user's work
# in a one-file build, where "beside the executable" is deleted on exit.
# -type f, and not the binary itself: the containing directory's own timestamp
# moves when the build writes into it, which is not the application writing.
written="$(find "$(dirname "$BINARY")" -type f -newer "$BINARY" 2>/dev/null \
           | grep -v "^$BINARY$" | wc -l)"
[ "$written" -eq 0 ]; check "nothing was written beside the executable" $?

echo
printf '  %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" = "0" ]
