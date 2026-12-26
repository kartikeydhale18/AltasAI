#!/usr/bin/env bash
set -euo pipefail

# Placeholder for the local benchmark smoke test runner.
# Update this script with the benchmark harness command once configured.
# Expected API base URL: http://127.0.0.1:8787

echo "Run the benchmark harness against http://${APP_HOST:-127.0.0.1}:${APP_PORT:-8787}"
echo "Endpoints: POST /find, POST /inspect, POST /open (contract: agent-search/1)"
