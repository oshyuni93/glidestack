package protocol

// AgentVersion is embedded into health responses, heartbeats, and binary manifests.
const AgentVersion = "2.0.0-go-grpc"

// HealthRequest maps to p2v.agent.v1.HealthRequest.
type HealthRequest struct {
	RequesterID string `json:"requester_id"`
}

// HealthResponse maps to p2v.agent.v1.HealthResponse.
type HealthResponse struct {
	AgentID          string  `json:"agent_id"`
	AgentVersion     string  `json:"agent_version"`
	OSType           string  `json:"os_type"`
	Architecture     string  `json:"architecture"`
	Hostname         string  `json:"hostname"`
	ActiveCBTBackend string  `json:"active_cbt_backend"`
	CBTStatus        string  `json:"cbt_status"`
	CPUPercent       float64 `json:"cpu_percent"`
	MemoryUsedBytes  uint64  `json:"memory_used_bytes"`
	UptimeSeconds    int64   `json:"uptime_seconds"`
	SimulateMode     bool    `json:"simulate_mode"`
}

// DiskSummary maps to p2v.agent.v1.DiskSummary.
type DiskSummary struct {
	Device              string `json:"device"`
	Serial              string `json:"serial"`
	SizeBytes           uint64 `json:"size_bytes"`
	IsInternal          bool   `json:"is_internal"`
	IsBootDisk          bool   `json:"is_boot_disk"`
	StorageLayout       string `json:"storage_layout"`
	CBTBackend          string `json:"cbt_backend"`
	CurrentGenerationID string `json:"current_generation_id"`
}

// CBTBackendCandidate maps to p2v.agent.v1.CBTBackendCandidate.
type CBTBackendCandidate struct {
	Backend   string `json:"backend"`
	Priority  int    `json:"priority"`
	Available bool   `json:"available"`
	Active    bool   `json:"active"`
	Version   string `json:"version"`
	Detail    string `json:"detail"`
}

// ProbeCBTRequest maps to p2v.agent.v1.ProbeCBTRequest.
type ProbeCBTRequest struct {
	PreferredBackend string `json:"preferred_backend"`
}

// ProbeCBTResponse maps to p2v.agent.v1.ProbeCBTResponse.
type ProbeCBTResponse struct {
	CBTCapable     bool                  `json:"cbt_capable"`
	ActiveBackend  string                `json:"active_backend"`
	CBTStatus      string                `json:"cbt_status"`
	MechanismLabel string                `json:"mechanism_label"`
	Candidates     []CBTBackendCandidate `json:"candidates"`
	TrackedDisks   []DiskSummary         `json:"tracked_disks"`
}

// DiscoverRequest maps to p2v.agent.v1.DiscoverRequest.
type DiscoverRequest struct {
	IncludeExternalDisks bool `json:"include_external_disks"`
}

// DiscoverResponse maps to p2v.agent.v1.DiscoverResponse.
type DiscoverResponse struct {
	Hostname     string           `json:"hostname"`
	OSType       string           `json:"os_type"`
	OSVersion    string           `json:"os_version"`
	Kernel       string           `json:"kernel"`
	Architecture string           `json:"architecture"`
	FirmwareType string           `json:"firmware_type"`
	CPUCores     uint32           `json:"cpu_cores"`
	MemoryBytes  uint64           `json:"memory_bytes"`
	Disks        []DiskSummary    `json:"disks"`
	CBTProbe     ProbeCBTResponse `json:"cbt_probe"`
}

// CreateSnapshotRequest maps to p2v.agent.v1.CreateSnapshotRequest.
type CreateSnapshotRequest struct {
	JobID             string `json:"job_id"`
	DiskID            string `json:"disk_id"`
	DevicePath        string `json:"device_path"`
	Mechanism         string `json:"mechanism"`
	FSFreeze          bool   `json:"fs_freeze"`
	AppQuiesceCommand string `json:"app_quiesce_command"`
	COWSizeBytes      uint64 `json:"cow_size_bytes"`
}

// CreateSnapshotResponse maps to p2v.agent.v1.CreateSnapshotResponse.
type CreateSnapshotResponse struct {
	SnapshotRef         string  `json:"snapshot_ref"`
	Mechanism           string  `json:"mechanism"`
	ConsistencyLevel    string  `json:"consistency_level"`
	ConsistencyEvidence string  `json:"consistency_evidence"`
	GenerationID        string  `json:"generation_id"`
	COWAllocatedBytes   uint64  `json:"cow_allocated_bytes"`
	COWUsedBytes        uint64  `json:"cow_used_bytes"`
	COWUsagePercent     float64 `json:"cow_usage_percent"`
	Checksum            string  `json:"checksum"`
}

// BlockExtent maps to p2v.agent.v1.BlockExtent.
type BlockExtent struct {
	Offset   uint64 `json:"offset"`
	Length   uint64 `json:"length"`
	Checksum string `json:"checksum"`
}

// ChangedBlocksRequest maps to p2v.agent.v1.ChangedBlocksRequest.
type ChangedBlocksRequest struct {
	DiskID               string `json:"disk_id"`
	DevicePath           string `json:"device_path"`
	BaselineGenerationID string `json:"baseline_generation_id"`
	TargetGenerationID   string `json:"target_generation_id"`
	CBTBackend           string `json:"cbt_backend"`
	BlockSizeBytes       uint32 `json:"block_size_bytes"`
}

// ChangedBlocksResponse maps to p2v.agent.v1.ChangedBlocksResponse.
type ChangedBlocksResponse struct {
	CBTBackend           string        `json:"cbt_backend"`
	BaselineGenerationID string        `json:"baseline_generation_id"`
	TargetGenerationID   string        `json:"target_generation_id"`
	ContinuityValid      bool          `json:"continuity_valid"`
	ChangedBytes         uint64        `json:"changed_bytes"`
	Extents              []BlockExtent `json:"extents"`
	CombinedChecksum     string        `json:"combined_checksum"`
	ThroughputMbps       float64       `json:"throughput_mbps"`
}

// StreamBlocksRequest maps to p2v.agent.v1.StreamBlocksRequest.
type StreamBlocksRequest struct {
	SessionID      string        `json:"session_id"`
	JobID          string        `json:"job_id"`
	DiskID         string        `json:"disk_id"`
	SnapshotRef    string        `json:"snapshot_ref"`
	GenerationID   string        `json:"generation_id"`
	BlockSizeBytes uint32        `json:"block_size_bytes"`
	CompressGzip   bool          `json:"compress_gzip"`
	Extents        []BlockExtent `json:"extents"`
}

// BlockChunk maps to p2v.agent.v1.BlockChunk.
type BlockChunk struct {
	SessionID    string `json:"session_id"`
	DiskID       string `json:"disk_id"`
	Offset       uint64 `json:"offset"`
	Length       uint64 `json:"length"`
	DataB64      string `json:"data_b64"`
	Compressed   bool   `json:"compressed"`
	Checksum     string `json:"checksum"`
	GenerationID string `json:"generation_id"`
	IsFinal      bool   `json:"is_final"`
}

// VerifySnapshotRequest maps to p2v.agent.v1.VerifySnapshotRequest.
type VerifySnapshotRequest struct {
	SnapshotRef string `json:"snapshot_ref"`
}

// VerifySnapshotResponse maps to p2v.agent.v1.VerifySnapshotResponse.
type VerifySnapshotResponse struct {
	Valid           bool    `json:"valid"`
	Status          string  `json:"status"`
	COWUsagePercent float64 `json:"cow_usage_percent"`
	Message         string  `json:"message"`
}

// DeleteSnapshotRequest maps to p2v.agent.v1.DeleteSnapshotRequest.
type DeleteSnapshotRequest struct {
	SnapshotRef         string `json:"snapshot_ref"`
	ReplicationVerified bool   `json:"replication_verified"`
}

// QuiesceRequest maps to p2v.agent.v1.QuiesceRequest.
type QuiesceRequest struct {
	JobID   string `json:"job_id"`
	Command string `json:"command"`
}

// FenceRequest maps to p2v.agent.v1.FenceRequest.
type FenceRequest struct {
	JobID  string `json:"job_id"`
	Action string `json:"action"`
}

// OperationResponse maps to p2v.agent.v1.OperationResponse / p2v.replication.v1.OperationResponse.
type OperationResponse struct {
	Accepted bool   `json:"accepted"`
	Status   string `json:"status"`
	Message  string `json:"message"`
}

// ExecuteScriptRequest maps to p2v.agent.v1.ExecuteScriptRequest.
type ExecuteScriptRequest struct {
	ExecutionID    string `json:"execution_id"`
	ScriptKey      string `json:"script_key"`
	Interpreter    string `json:"interpreter"`
	Content        string `json:"content"`
	TimeoutSeconds uint32 `json:"timeout_seconds"`
}

// ExecuteScriptResponse maps to p2v.agent.v1.ExecuteScriptResponse.
type ExecuteScriptResponse struct {
	ExecutionID string `json:"execution_id"`
	Status      string `json:"status"`
	ExitCode    int32  `json:"exit_code"`
	Stdout      string `json:"stdout"`
	Stderr      string `json:"stderr"`
	DurationMs  int64  `json:"duration_ms"`
	Simulated   bool   `json:"simulated"`
}

// ControlAgentRequest maps to p2v.agent.v1.ControlAgentRequest.
type ControlAgentRequest struct {
	Action                   string `json:"action"`
	PreferredCBTBackend      string `json:"preferred_cbt_backend"`
	HeartbeatIntervalSeconds uint32 `json:"heartbeat_interval_seconds"`
	LogLevel                 string `json:"log_level"`
	BinaryURL                string `json:"binary_url"`
	ExpectedSHA256           string `json:"expected_sha256"`
}

// ControlAgentResponse maps to p2v.agent.v1.ControlAgentResponse.
type ControlAgentResponse struct {
	Accepted                 bool   `json:"accepted"`
	Action                   string `json:"action"`
	Status                   string `json:"status"`
	Message                  string `json:"message"`
	ActiveCBTBackend         string `json:"active_cbt_backend"`
	CBTStatus                string `json:"cbt_status"`
	HeartbeatIntervalSeconds uint32 `json:"heartbeat_interval_seconds"`
	AgentVersion             string `json:"agent_version"`
}

// --- Phase 3 Forward-Compatible p2v.replication.v1 Messages ---

// StartReplicationRequest maps to p2v.replication.v1.StartRequest.
type StartReplicationRequest struct {
	JobID          string `json:"job_id"`
	SourceDiskID   string `json:"source_disk_id"`
	SnapshotID     string `json:"snapshot_id"`
	DestinationID  string `json:"destination_id"`
	DiskSizeBytes  uint64 `json:"disk_size_bytes"`
	BlockSizeBytes uint32 `json:"block_size_bytes"`
	GenerationID   string `json:"generation_id"`
}

// StartReplicationResponse maps to p2v.replication.v1.StartResponse.
type StartReplicationResponse struct {
	SessionID     string `json:"session_id"`
	EngineVersion string `json:"engine_version"`
}

// ReplicationStatusRequest maps to p2v.replication.v1.StatusRequest.
type ReplicationStatusRequest struct {
	SessionID string `json:"session_id"`
}

// ReplicationStatusResponse maps to p2v.replication.v1.StatusResponse.
type ReplicationStatusResponse struct {
	State          string `json:"state"`
	TotalBytes     uint64 `json:"total_bytes"`
	CompletedBytes uint64 `json:"completed_bytes"`
	CheckpointID   string `json:"checkpoint_id"`
	ErrorCode      string `json:"error_code"`
}

// VerifyReplicationResponse maps to p2v.replication.v1.VerifyResponse.
type VerifyReplicationResponse struct {
	Verified          bool   `json:"verified"`
	ChecksumAlgorithm string `json:"checksum_algorithm"`
	Checksum          string `json:"checksum"`
	Message           string `json:"message"`
}
