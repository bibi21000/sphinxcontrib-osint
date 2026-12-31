#!/usr/bin/env bash
# Build the Xapian library and its Python bindings (pip doesn't provide them) for
# the current "python", into $XAPIAN_PREFIX. The bindings go to $XAPIAN_PREFIX/python,
# to be added to PYTHONPATH. Does nothing if they are already there (CI cache).
set -euo pipefail

XAPIAN_PREFIX="${XAPIAN_PREFIX:-$HOME/xapian}"
# Same version as the Docker image and the Makefile
XAPIAN_VERSION="${XAPIAN_VERSION:-$(sed -n 's/^XAPIAN=//p' Makefile.xapian)}"
XAPIAN_URL="${XAPIAN_URL:-https://oligarchy.co.uk/xapian/$XAPIAN_VERSION}"
PYTHON_BIN="$(python -c 'import sys; print(sys.executable)')"

if PYTHONPATH="$XAPIAN_PREFIX/python" "$PYTHON_BIN" -c 'import xapian' 2>/dev/null; then
    echo "Xapian already installed in $XAPIAN_PREFIX"
    exit 0
fi

build="$(mktemp -d)"
trap 'rm -rf "$build"' EXIT
cd "$build"

for name in xapian-core xapian-bindings; do
    curl -fsSL --retry 3 -O "$XAPIAN_URL/$name-$XAPIAN_VERSION.tar.xz"
    tar xf "$name-$XAPIAN_VERSION.tar.xz"
done

# Not $(nproc): in a CircleCI Docker executor it reports the CPUs of the host, not
# those of the resource class, and too many g++ processes exhaust the memory.
JOBS="${XAPIAN_JOBS:-4}"

cd "$build/xapian-core-$XAPIAN_VERSION"
./configure --prefix="$XAPIAN_PREFIX"
make -j"$JOBS"
make install

cd "$build/xapian-bindings-$XAPIAN_VERSION"
./configure --prefix="$XAPIAN_PREFIX" --with-python3 --disable-documentation \
    XAPIAN_CONFIG="$XAPIAN_PREFIX/bin/xapian-config" \
    PYTHON3="$PYTHON_BIN" PYTHON3_LIB="$XAPIAN_PREFIX/python"
make -j"$JOBS"
make install
