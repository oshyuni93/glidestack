package cbt

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"runtime"
	"strings"
	"sync"

	"glidestack/agent/internal/protocol"
)

// Provider abstracts OS-specific multi-backend CBT probing, snapshots, and block reading.
type Provider interface {
	OSType() string
	DiscoverHost(includeExternal bool) protocol.DiscoverResponse
	ProbeCBT(preferredBackend string) protocol.ProbeCBTResponse
	CreateSnapshot(req protocol.CreateSnapshotRequest) (protocol.CreateSnapshotResponse, error)
	VerifySnapshot(snapshotRef string) protocol.VerifySnapshotResponse
	DeleteSnapshot(snapshotRef string, replicationVerified bool) protocol.OperationResponse
	GetChangedBlocks(req protocol.ChangedBlocksRequest) (protocol.ChangedBlocksResponse, error)
	ReadExtent(snapshotRef string, offset, length uint64) ([]byte, error)
	QuiesceHost(req protocol.QuiesceRequest) protocol.OperationResponse
	FenceHost(req protocol.FenceRequest) protocol.OperationResponse
}

// Engine wraps the active OS provider (or simulator) and tracks snapshot/generation continuity.
type Engine struct {
	mu               sync.RWMutex
	provider         Provider
	simulate         bool
	preferredBackend string
	lastProbe        protocol.ProbeCBTResponse
	generations      map[string]string // disk_id -> latest generation_id
}

// NewEngine constructs a multi-backend CBT Engine for the current OS (or simulation mode).
func NewEngine(simulate bool, preferredBackend string, simulatedOS string) *Engine {
	if preferredBackend == "" {
		preferredBackend = "auto"
	}
	var p Provider
	if simulate {
		p = NewSimulatorProvider(simulatedOS)
	} else {
		p = newOSProvider()
	}
	eng := &Engine{
		provider:         p,
		simulate:         simulate,
		preferredBackend: preferredBackend,
		generations:      make(map[string]string),
	}
	eng.lastProbe = p.ProbeCBT(preferredBackend)
	return eng
}

// OSType returns "Linux" or "Windows".
func (e *Engine) OSType() string {
	return e.provider.OSType()
}

// IsSimulated returns true when running with --simulate.
func (e *Engine) IsSimulated() bool {
	return e.simulate
}

// DiscoverHost runs OS + disk + CBT discovery.
func (e *Engine) DiscoverHost(includeExternal bool) protocol.DiscoverResponse {
	resp := e.provider.DiscoverHost(includeExternal)
	e.mu.Lock()
	e.lastProbe = resp.CBTProbe
	e.mu.Unlock()
	return resp
}

// ProbeCBT detects all available CBT backends and selects the best active one.
func (e *Engine) ProbeCBT(preferred string) protocol.ProbeCBTResponse {
	if preferred == "" {
		preferred = e.preferredBackend
	}
	resp := e.provider.ProbeCBT(preferred)
	e.mu.Lock()
	e.lastProbe = resp
	e.mu.Unlock()
	return resp
}

// LastProbe returns the most recent CBT probe result without re-running OS tools.
func (e *Engine) LastProbe() protocol.ProbeCBTResponse {
	e.mu.RLock()
	defer e.mu.RUnlock()
	return e.lastProbe
}

// CreateSnapshot creates a point-in-time snapshot and records its generation_id.
func (e *Engine) CreateSnapshot(req protocol.CreateSnapshotRequest) (protocol.CreateSnapshotResponse, error) {
	resp, err := e.provider.CreateSnapshot(req)
	if err != nil {
		return resp, err
	}
	e.mu.Lock()
	e.generations[req.DiskID] = resp.GenerationID
	e.mu.Unlock()
	return resp, nil
}

// VerifySnapshot verifies snapshot COW health.
func (e *Engine) VerifySnapshot(snapshotRef string) protocol.VerifySnapshotResponse {
	return e.provider.VerifySnapshot(snapshotRef)
}

// DeleteSnapshot releases a snapshot after verification.
func (e *Engine) DeleteSnapshot(snapshotRef string, replicationVerified bool) protocol.OperationResponse {
	return e.provider.DeleteSnapshot(snapshotRef, replicationVerified)
}

// GetChangedBlocks queries changed block extents via the active CBT backend.
func (e *Engine) GetChangedBlocks(req protocol.ChangedBlocksRequest) (protocol.ChangedBlocksResponse, error) {
	probe := e.LastProbe()
	if !probe.CBTCapable {
		return protocol.ChangedBlocksResponse{
			CBTBackend:      "none",
			ContinuityValid: false,
		}, fmt.Errorf("CBT_NOT_SUPPORTED: no verified CBT backend active on %s", e.OSType())
	}
	if req.CBTBackend == "" || req.CBTBackend == "auto" {
		req.CBTBackend = probe.ActiveBackend
	}
	resp, err := e.provider.GetChangedBlocks(req)
	if err == nil && resp.TargetGenerationID != "" {
		e.mu.Lock()
		e.generations[req.DiskID] = resp.TargetGenerationID
		e.mu.Unlock()
	}
	return resp, err
}

// ReadExtent reads exact block bytes from snapshotRef at [offset, offset+length).
func (e *Engine) ReadExtent(snapshotRef string, offset, length uint64) ([]byte, error) {
	return e.provider.ReadExtent(snapshotRef, offset, length)
}

// QuiesceHost executes host/app quiesce before final Cutover sync.
func (e *Engine) QuiesceHost(req protocol.QuiesceRequest) protocol.OperationResponse {
	return e.provider.QuiesceHost(req)
}

// FenceHost isolates or shuts down the source server during Cutover.
func (e *Engine) FenceHost(req protocol.FenceRequest) protocol.OperationResponse {
	return e.provider.FenceHost(req)
}

// SelectBackend picks the active backend from candidates obeying preferredBackend or highest priority.
func SelectBackend(candidates []protocol.CBTBackendCandidate, preferred string) (string, bool) {
	preferred = strings.TrimSpace(strings.ToLower(preferred))
	activeIdx := -1

	if preferred != "" && preferred != "auto" {
		for i := range candidates {
			if strings.ToLower(candidates[i].Backend) == preferred && candidates[i].Available {
				activeIdx = i
				break
			}
		}
	}
	if activeIdx == -1 {
		bestPriority := 1 << 30
		for i := range candidates {
			if candidates[i].Available && candidates[i].Priority < bestPriority {
				bestPriority = candidates[i].Priority
				activeIdx = i
			}
		}
	}
	if activeIdx >= 0 {
		candidates[activeIdx].Active = true
		return candidates[activeIdx].Backend, true
	}
	return "none", false
}

// ReadFileExtent reads a slice [offset, offset+length) directly from a block device or regular file.
func ReadFileExtent(path string, offset, length uint64) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()

	if _, err := f.Seek(int64(offset), io.SeekStart); err != nil {
		return nil, err
	}
	buf := make([]byte, length)
	n, err := io.ReadFull(f, buf)
	if err != nil && err != io.ErrUnexpectedEOF && err != io.EOF {
		return nil, err
	}
	return buf[:n], nil
}

// SHA256Hex returns lowercase hex SHA-256 of data.
func SHA256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// RuntimeOSType maps runtime.GOOS to GlideStack canonical OS name.
func RuntimeOSType() string {
	if runtime.GOOS == "windows" {
		return "Windows"
	}
	return "Linux"
}
