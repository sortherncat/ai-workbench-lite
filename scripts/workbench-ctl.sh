#!/usr/bin/env bash
set -euo pipefail

source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
python=$(command -v python3) || { echo 'python3 is required' >&2; exit 1; }
export AI_WORKBENCH_ROOT=${AI_WORKBENCH_ROOT:-"$source_root"}
AI_WORKBENCH_ROOT=$("$python" -c 'import pathlib, sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$AI_WORKBENCH_ROOT")
if [[ $# -eq 0 ]]; then set -- status; fi
cd "$source_root"
exec "$python" -m engine.daemon "$@"
