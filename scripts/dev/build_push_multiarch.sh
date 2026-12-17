#!/usr/bin/env bash
# Local replica of .github/workflows/reusable-build-and-push.yml: multiplatform
# (amd64+arm64) build pushed to GHCR with the same registry cache and labels.
# Usage: scripts/dev/build_push_multiarch.sh [tag ...]
#   Default tag is sha-<short sha> (what workflow_dispatch pushes on CI).
#   Examples: pr-636, local, "v3.3.3 latest".
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

SHA=$(git rev-parse --short HEAD)
HEAD_SHA=$(git rev-parse HEAD)
VERSION="$(git describe --tags --abbrev=0)+${SHA}"

# image = ghcr.io/<owner>/<repo>, same as ${{ github.repository }}
SLUG=$(git remote get-url origin | sed -E 's#^(git@github.com:|https://github.com/)##; s#\.git$##')
IMAGE="ghcr.io/${SLUG}"

TAGS=()
if [ $# -eq 0 ]; then
    TAGS+=("$IMAGE:sha-${SHA}")
else
    for t in "$@"; do TAGS+=("$IMAGE:$t"); done
fi

# base.py reads release.txt at import time; CI regenerates it before the build.
release_backup=$(mktemp)
cp release.txt "$release_backup"
trap 'cp "$release_backup" release.txt; rm -f "$release_backup"' EXIT
echo "$VERSION" > release.txt

GHCR_USER=$(gh api user -q .login)
gh auth token | docker login ghcr.io -u "$GHCR_USER" --password-stdin

# arm64 emulation and a docker-container builder are both needed for
# multiplatform builds with a registry cache.
if [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
    docker run --privileged --rm tonistiigi/binfmt --install arm64
fi
BUILDER=cm-multiarch
docker buildx inspect "$BUILDER" >/dev/null 2>&1 || \
    docker buildx create --name "$BUILDER" --driver docker-container
docker buildx inspect "$BUILDER" --bootstrap >/dev/null

tag_args=()
for t in "${TAGS[@]}"; do tag_args+=(--tag "$t"); done

docker buildx build . \
    --builder "$BUILDER" \
    --platform linux/amd64,linux/arm64 \
    --pull \
    "${tag_args[@]}" \
    --label "org.opencontainers.image.source=https://github.com/${SLUG}" \
    --label "org.opencontainers.image.revision=${HEAD_SHA}" \
    --label "org.opencontainers.image.version=${VERSION}" \
    --label "org.opencontainers.image.created=$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    --cache-from "type=registry,ref=${IMAGE}:buildcache" \
    --cache-to "type=registry,ref=${IMAGE}:buildcache,mode=max" \
    --annotation "index:org.opencontainers.image.description=Multiarch Docker image for the Cousins Matter application (https://github.com/leolivier/cousins-matter)" \
    --push
