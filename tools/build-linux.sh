#!/usr/bin/env bash
# Build the Linux binary that gets published, inside a Debian 12 container.
#
# A binary carries the system libraries of the machine that built it, and
# those ask for that machine's C library or a newer one. Built on a recent
# distribution, it does not start on an older one; built on Debian 12, it
# starts on Debian 12 and everything since.
#
#   bash tools/build-linux.sh        # writes dist/podlibre
#
# Needs podman or docker.
set -eu

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="docker.io/library/python:3.14-bookworm"
RUNNER="$(command -v podman || command -v docker)"

# What Qt loads from the system and PyInstaller copies into the binary. A
# library missing here is left out without failing the build, and is then
# missing on the machine that runs it. GTK is left to that machine on
# purpose: it is only there for the desktop's own file dialogs.
LIBRARIES="libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 libpulse0 libgl1
  libegl1 libopengl0 libfontconfig1 libxcb-cursor0 libxcb-icccm4
  libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0
  libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxcb-xfixes0
  libwayland-client0 libwayland-cursor0 libwayland-egl1 libasound2
  libxrandr2"

mkdir -p "$PROJECT/dist"
"$RUNNER" run --rm \
  -v "$PROJECT":/src:ro -v "$PROJECT/dist":/out \
  -e LIBRARIES="$LIBRARIES" "$IMAGE" bash -euc '
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends $LIBRARIES >/dev/null
    python -m venv /venv
    /venv/bin/pip install -q --disable-pip-version-check \
      -r /src/requirements-build.txt
    # A copy, so the build leaves nothing in the source tree.
    mkdir /work
    tar -C /src --exclude=./build --exclude=./dist --exclude=./env \
      --exclude=./site --exclude=./.git -cf - . | tar -C /work -xf -
    cd /work
    /venv/bin/pyinstaller --noconfirm --distpath /out --workpath /tmp/build \
      podlibre.spec
  '
echo "Built $PROJECT/dist/podlibre"
