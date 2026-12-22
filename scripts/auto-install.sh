#!/bin/sh
set -eu

if command -v curl >/dev/null 2>&1; then
    fetch() { curl -fsSL "$1"; }
    download() { curl -fsSL -o "$2" "$1"; }
elif command -v wget >/dev/null 2>&1; then
    fetch() { wget -qO- "$1"; }
    download() { wget -q -O "$2" "$1"; }
else
    echo "neither curl nor wget is installed" >&2
    exit 1
fi

python=
for candidate in python3.14 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 \
        && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 14))' 2>/dev/null; then
        python=$candidate
        break
    fi
done
if [ -z "$python" ]; then
    echo "Python 3.14+ is required" >&2
    exit 1
fi

tag_name=$(fetch https://api.github.com/repos/leolivier/cousins-matter/releases/latest \
    | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
if [ -z "$tag_name" ]; then
    echo "Unable to determine the latest release from GitHub" >&2
    exit 1
fi

script_url="https://raw.githubusercontent.com/leolivier/cousins-matter/refs/tags/$tag_name/scripts/manage_cousins_matter.py"
script_file=$(mktemp)
trap 'rm -f "$script_file"' EXIT
download "$script_url" "$script_file"
"$python" "$script_file" install -r "$tag_name"
