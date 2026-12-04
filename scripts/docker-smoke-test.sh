#!/usr/bin/env bash
# No shell evaluation of operator-supplied arguments.
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec python3 "$here/docker_validation.py" smoke "$@"
