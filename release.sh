#!/usr/bin/env bash
# Build the release from the last commit: one installer file that holds the app, and its checksum.
set -euo pipefail
cd -- "$(dirname -- "$0")"
[[ -z $(git status --porcelain --untracked-files=no) ]] || { echo 'Commit your changes first.' >&2; exit 1; }
version=$(<VERSION)
out=dist
mkdir -p "$out"
file=$out/OpenSky-$version-installer.sh
{
    sed "s/@VERSION@/$version/" installer-head.sh
    echo "payload() { base64 -d <<'OPENSKY'"
    git archive --format=tar HEAD -- . ':!bench' ':!docs/images' ':!test_*.py' ':!live_test.py' ':!release.sh' \
        ':!installer-head.sh' ':!PLAN.md' ':!.gitignore' | xz -9 | base64 -w 120
    echo OPENSKY
    echo '}'
    echo 'main "$@"'
} > "$file"
chmod 755 "$file"
( cd "$out" && sha256sum "$(basename "$file")" > SHA256SUMS )
ls -lh "$file"
cat "$out/SHA256SUMS"
