#!/usr/bin/env bash
# The full run is sequential; real operations require explicit authorization.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec python3 "$here/docker_validation.py" full "$@"
