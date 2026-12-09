#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${SCRIPT_DIR}/../backend/agent_binaries"
VERSION="2.0.0-go-grpc"

mkdir -p "${OUT_DIR}"
cd "${SCRIPT_DIR}"

echo "[1/3] Running Go unit & gRPC streaming tests..."
go test -v ./...

echo "[2/3] Cross-compiling air-gapped static native binaries..."
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags="-s -w" \
  -o "${OUT_DIR}/glidestack-agent-linux-amd64" ./cmd/glidestack-agent

CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags="-s -w" \
  -o "${OUT_DIR}/glidestack-agent-windows-amd64.exe" ./cmd/glidestack-agent

echo "[3/3] Generating SHA-256 air-gapped binary manifest..."
LNX_SHA="$(sha256sum "${OUT_DIR}/glidestack-agent-linux-amd64" | awk '{print $1}')"
LNX_SIZE="$(stat -c%s "${OUT_DIR}/glidestack-agent-linux-amd64")"
WIN_SHA="$(sha256sum "${OUT_DIR}/glidestack-agent-windows-amd64.exe" | awk '{print $1}')"
WIN_SIZE="$(stat -c%s "${OUT_DIR}/glidestack-agent-windows-amd64.exe")"
BUILT_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

cat > "${OUT_DIR}/manifest.json" <<EOF
{
  "version": "${VERSION}",
  "built_at": "${BUILT_AT}",
  "binaries": [
    {
      "filename": "glidestack-agent-linux-amd64",
      "os_type": "Linux",
      "architecture": "amd64",
      "version": "${VERSION}",
      "size_bytes": ${LNX_SIZE},
      "sha256": "${LNX_SHA}",
      "cbt_backends": ["dm-era", "lvm_thin_delta", "blksnap"]
    },
    {
      "filename": "glidestack-agent-windows-amd64.exe",
      "os_type": "Windows",
      "architecture": "amd64",
      "version": "${VERSION}",
      "size_bytes": ${WIN_SIZE},
      "sha256": "${WIN_SHA}",
      "cbt_backends": ["windows_cbt_filter", "vss_block_hash_diff"]
    }
  ]
}
EOF

echo "Built air-gapped Go Agent binaries in ${OUT_DIR}:"
ls -lh "${OUT_DIR}"
