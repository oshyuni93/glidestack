package cbt

import (
	"fmt"
	"os"
	"runtime"
	"strings"
	"time"

	"glidestack/agent/internal/protocol"
)

// SimulatorProvider provides deterministic multi-backend CBT behavior for both Linux and Windows
// so the compiled native Go Agent binary can be E2E tested locally and in CI without kernel modules.
type SimulatorProvider struct {
	osType string
}

// NewSimulatorProvider creates a simulated provider for "Linux" or "Windows".
func NewSimulatorProvider(osType string) *SimulatorProvider {
	osType = strings.TrimSpace(osType)
	if strings.EqualFold(osType, "windows") {
		osType = "Windows"
	} else if strings.EqualFold(osType, "linux") {
		osType = "Linux"
	} else {
		osType = RuntimeOSType()
	}
	return &SimulatorProvider{osType: osType}
}

func (s *SimulatorProvider) OSType() string { return s.osType }

func (s *SimulatorProvider) ProbeCBT(preferredBackend string) protocol.ProbeCBTResponse {
	var candidates []protocol.CBTBackendCandidate
	var disks []protocol.DiskSummary

	if s.osType == "Windows" {
		candidates = []protocol.CBTBackendCandidate{
			{
				Backend:   "windows_cbt_filter",
				Priority:  1,
				Available: true,
				Version:   "win-cbt-flt-2.0.0",
				Detail:    "Simulated Windows Upper-Filter Volume CBT Driver (\\Device\\GlideStackCBT)",
			},
			{
				Backend:   "vss_block_hash_diff",
				Priority:  2,
				Available: true,
				Version:   "vss-hashdiff-2.0.0",
				Detail:    "Simulated Windows VSS Shadow Copy + 4MiB Block-Hash Diff",
			},
		}
		active, capable := SelectBackend(candidates, preferredBackend)
		disks = []protocol.DiskSummary{
			{
				Device:              `\\.\PhysicalDrive0`,
				Serial:              "SN-AGENT-WIN-001",
				SizeBytes:           128849018880,
				IsInternal:          true,
				IsBootDisk:          true,
				StorageLayout:       "Standard",
				CBTBackend:          active,
				CurrentGenerationID: "vss-era-101",
			},
			{
				Device:              `\\.\PhysicalDrive1`,
				Serial:              "SN-AGENT-WIN-002",
				SizeBytes:           268435456000,
				IsInternal:          true,
				IsBootDisk:          false,
				StorageLayout:       "Standard",
				CBTBackend:          active,
				CurrentGenerationID: "vss-era-101",
			},
		}
		return protocol.ProbeCBTResponse{
			CBTCapable:     capable,
			ActiveBackend:  active,
			CBTStatus:      "ACTIVE",
			MechanismLabel: fmt.Sprintf("Go Native Agent CBT (%s)", active),
			Candidates:     candidates,
			TrackedDisks:   disks,
		}
	}

	// Linux multi-backend candidates
	candidates = []protocol.CBTBackendCandidate{
		{
			Backend:   "dm-era",
			Priority:  1,
			Available: true,
			Version:   "dm-era-kernel-6.8",
			Detail:    "Simulated Linux Device-Mapper dm-era kernel block tracker (era_invalidate)",
		},
		{
			Backend:   "lvm_thin_delta",
			Priority:  2,
			Available: true,
			Version:   "thin-provisioning-tools-1.0",
			Detail:    "Simulated LVM Thin Pool snapshot delta (thin_delta)",
		},
		{
			Backend:   "blksnap",
			Priority:  3,
			Available: true,
			Version:   "blksnap-6.1",
			Detail:    "Simulated Linux blksnap/dattobd kernel CBT module",
		},
	}
	active, capable := SelectBackend(candidates, preferredBackend)
	disks = []protocol.DiskSummary{
		{
			Device:              "/dev/sda",
			Serial:              "SN-AGENT-LNX-001",
			SizeBytes:           107374182400,
			IsInternal:          true,
			IsBootDisk:          true,
			StorageLayout:       "LVM",
			CBTBackend:          active,
			CurrentGenerationID: "era-42",
		},
		{
			Device:              "/dev/sdb",
			Serial:              "SN-AGENT-LNX-002",
			SizeBytes:           214748364800,
			IsInternal:          true,
			IsBootDisk:          false,
			StorageLayout:       "ThinLVM",
			CBTBackend:          active,
			CurrentGenerationID: "era-42",
		},
	}
	return protocol.ProbeCBTResponse{
		CBTCapable:     capable,
		ActiveBackend:  active,
		CBTStatus:      "ACTIVE",
		MechanismLabel: fmt.Sprintf("Go Native Agent CBT (%s)", active),
		Candidates:     candidates,
		TrackedDisks:   disks,
	}
}

func (s *SimulatorProvider) DiscoverHost(includeExternal bool) protocol.DiscoverResponse {
	hostname, _ := os.Hostname()
	if hostname == "" {
		hostname = "sim-agent-host"
	}
	probe := s.ProbeCBT("auto")
	osVer := "Ubuntu 24.04.1 LTS (Go Agent Verified)"
	kernel := "6.8.0-45-generic"
	if s.osType == "Windows" {
		osVer = "Microsoft Windows Server 2022 Standard (Go Agent Verified)"
		kernel = "10.0.20348"
	}
	return protocol.DiscoverResponse{
		Hostname:     hostname,
		OSType:       s.osType,
		OSVersion:    osVer,
		Kernel:       kernel,
		Architecture: runtime.GOARCH,
		FirmwareType: "UEFI",
		CPUCores:     8,
		MemoryBytes:  34359738368,
		Disks:        probe.TrackedDisks,
		CBTProbe:     probe,
	}
}

func (s *SimulatorProvider) CreateSnapshot(req protocol.CreateSnapshotRequest) (protocol.CreateSnapshotResponse, error) {
	genID := fmt.Sprintf("gen-agent-%d", time.Now().UnixNano()%1000000)
	mech := "LVM_AGENT_CBT"
	cons := "Filesystem-consistent"
	ev := "Go Native Agent atomic fsfreeze + snapshot"
	if s.osType == "Windows" {
		mech = "VSS_AGENT_CBT"
		cons = "Application-consistent"
		ev = "Go Native Agent VSS Requester + stable writers"
	} else if req.AppQuiesceCommand != "" {
		cons = "Application-consistent"
		ev = "Go Native Agent pre-snapshot quiesce hook + fsfreeze"
	}
	snapRef := fmt.Sprintf("agent-snap://%s/%s/%s", strings.ToLower(s.osType), req.DiskID, genID)
	return protocol.CreateSnapshotResponse{
		SnapshotRef:         snapRef,
		Mechanism:           mech,
		ConsistencyLevel:    cons,
		ConsistencyEvidence: ev,
		GenerationID:        genID,
		COWAllocatedBytes:   17179869184,
		COWUsedBytes:        671088640,
		COWUsagePercent:     3.9,
		Checksum:            SHA256Hex([]byte(snapRef)),
	}, nil
}

func (s *SimulatorProvider) VerifySnapshot(snapshotRef string) protocol.VerifySnapshotResponse {
	return protocol.VerifySnapshotResponse{
		Valid:           true,
		Status:          "VERIFIED",
		COWUsagePercent: 3.9,
		Message:         fmt.Sprintf("Go Agent snapshot '%s' verified healthy (COW 3.9%%)", snapshotRef),
	}
}

func (s *SimulatorProvider) DeleteSnapshot(snapshotRef string, replicationVerified bool) protocol.OperationResponse {
	if !replicationVerified {
		return protocol.OperationResponse{
			Accepted: false,
			Status:   "REJECTED",
			Message:  "SNAPSHOT_DELETE_FORBIDDEN: replication_verified must be true",
		}
	}
	return protocol.OperationResponse{
		Accepted: true,
		Status:   "RELEASED",
		Message:  fmt.Sprintf("Snapshot '%s' safely released by Go Agent", snapshotRef),
	}
}

func (s *SimulatorProvider) GetChangedBlocks(req protocol.ChangedBlocksRequest) (protocol.ChangedBlocksResponse, error) {
	// Return 3 deterministic changed extents within the 16 MiB staging image range so real RAW patching works end-to-end!
	extents := []protocol.BlockExtent{
		{Offset: 1 * 1024 * 1024, Length: 512 * 1024},
		{Offset: 4 * 1024 * 1024, Length: 1024 * 1024},
		{Offset: 10 * 1024 * 1024, Length: 512 * 1024},
	}
	var total uint64
	var hashInput strings.Builder
	for i := range extents {
		payload := buildSimulatedExtentPayload(req.DiskID, req.TargetGenerationID, extents[i].Offset, extents[i].Length)
		extents[i].Checksum = SHA256Hex(payload)
		total += extents[i].Length
		hashInput.WriteString(extents[i].Checksum)
	}
	targetGen := req.TargetGenerationID
	if targetGen == "" {
		targetGen = fmt.Sprintf("%s-delta", req.BaselineGenerationID)
	}
	return protocol.ChangedBlocksResponse{
		CBTBackend:           req.CBTBackend,
		BaselineGenerationID: req.BaselineGenerationID,
		TargetGenerationID:   targetGen,
		ContinuityValid:      true,
		ChangedBytes:         total,
		Extents:              extents,
		CombinedChecksum:     SHA256Hex([]byte(hashInput.String())),
		ThroughputMbps:       780.5,
	}, nil
}

func buildSimulatedExtentPayload(diskID, generationID string, offset, length uint64) []byte {
	buf := make([]byte, length)
	marker := fmt.Sprintf("GLIDESTACK-GO-AGENT-CBT:%s:%s:@%d", diskID, generationID, offset)
	copy(buf, []byte(marker))
	if length >= 4 {
		buf[length-4] = 0x43 // 'C'
		buf[length-3] = 0x42 // 'B'
		buf[length-2] = 0x54 // 'T'
		buf[length-1] = 0x02 // Phase 2
	}
	return buf
}

func (s *SimulatorProvider) ReadExtent(snapshotRef string, offset, length uint64) ([]byte, error) {
	// If snapshotRef points to a real file on disk, read it directly; otherwise produce deterministic CBT block data.
	if _, err := os.Stat(snapshotRef); err == nil {
		return ReadFileExtent(snapshotRef, offset, length)
	}
	return buildSimulatedExtentPayload(snapshotRef, "sim", offset, length), nil
}

func (s *SimulatorProvider) QuiesceHost(req protocol.QuiesceRequest) protocol.OperationResponse {
	return protocol.OperationResponse{
		Accepted: true,
		Status:   "QUIESCED",
		Message:  fmt.Sprintf("Simulated %s host quiesced for job %s", s.osType, req.JobID),
	}
}

func (s *SimulatorProvider) FenceHost(req protocol.FenceRequest) protocol.OperationResponse {
	return protocol.OperationResponse{
		Accepted: true,
		Status:   "FENCED",
		Message:  fmt.Sprintf("Simulated %s host fenced (%s) for job %s", s.osType, req.Action, req.JobID),
	}
}
