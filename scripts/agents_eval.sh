#!/bin/sh
# Run the agent evaluations that change data (planted incidents, prompt-injection cases) on the TEST database, never the real one:
# stops the agent services, starts them on envirosense_test, runs the evaluation, and starts them again on the real database.
# Usage: sh app/scripts/agents_eval.sh drills|injection|risks|compliance
# The drafter and audit evaluations only read the records; run them directly: .venv/bin/python -m app.agents.evals.run_evals drafter|audit
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
mode="${1:?usage: agents_eval.sh drills|injection|risks|compliance}"
(cd app && ENVIROSENSE_TEST_DB=1 "$root/.venv/bin/python" -m alembic -c alembic.ini upgrade head)   # the test database follows the code
sh app/scripts/agents.sh stop
trap 'sh app/scripts/agents.sh stop; sh app/scripts/agents.sh start' EXIT
ENVIROSENSE_TEST_DB=1 sh app/scripts/agents.sh start
sleep 45                                                 # the tool server loads the application modules
ENVIROSENSE_TEST_DB=1 TORCH_DISABLE_NATIVE_JIT=1 CUDA_VISIBLE_DEVICES= PYTHONPATH="$root" "$root/.venv/bin/python" -m app.agents.evals.run_evals "$mode"
