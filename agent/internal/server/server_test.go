package server

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"

	"glidestack/agent/internal/cbt"
	"glidestack/agent/internal/protocol"
)

func callUnaryGRPC(t *testing.T, ts *httptest.Server, path, token string, reqObj, respObj any) string {
	t.Helper()
	payload, err := json.Marshal(reqObj)
	if err != nil {
		t.Fatalf("marshal req: %v", err)
	}
	frame, err := protocol.EncodeGRPCFrame(payload, false)
	if err != nil {
		t.Fatalf("encode frame: %v", err)
	}
	req, err := http.NewRequest(http.MethodPost, ts.URL+path, bytes.NewReader(frame))
	if err != nil {
		t.Fatalf("new req: %v", err)
	}
	req.Header.Set("Content-Type", protocol.ContentTypeGRPCJSON)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := ts.Client().Do(req)
	if err != nil {
		t.Fatalf("do req: %v", err)
	}
	defer resp.Body.Close()

	grpcStatus := resp.Header.Get("Grpc-Status")
	if grpcStatus == "0" && respObj != nil {
		raw, err := protocol.ReadGRPCFrame(resp.Body)
		if err != nil {
			t.Fatalf("read grpc response frame: %v", err)
		}
		if err := json.Unmarshal(raw, respObj); err != nil {
			t.Fatalf("unmarshal resp: %v", err)
		}
	}
	return grpcStatus
}

func TestLinuxAndWindowsMultiBackendCBTProbeAndStreaming(t *testing.T) {
	// 1. Linux simulated agent with auth token
	eng := cbt.NewEngine(true, "auto", "Linux")
	srv := New(Config{AgentID: "agt-test-lnx", AuthToken: "secret-tok-1"}, eng)
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	// Auth rejection check
	stNoAuth := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/HealthCheck", "", protocol.HealthRequest{}, nil)
	if stNoAuth != "16" {
		t.Fatalf("expected gRPC UNAUTHENTICATED(16), got %s", stNoAuth)
	}

	// HealthCheck
	var health protocol.HealthResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/HealthCheck", "secret-tok-1", protocol.HealthRequest{RequesterID: "worker-1"}, &health); st != "0" {
		t.Fatalf("HealthCheck failed with status %s", st)
	}
	if health.ActiveCBTBackend != "dm-era" || health.OSType != "Linux" {
		t.Fatalf("unexpected health response: %+v", health)
	}

	// ProbeCBT with preferred backend = lvm_thin_delta
	var probe protocol.ProbeCBTResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/ProbeCBT", "secret-tok-1", protocol.ProbeCBTRequest{PreferredBackend: "lvm_thin_delta"}, &probe); st != "0" {
		t.Fatalf("ProbeCBT failed: %s", st)
	}
	if !probe.CBTCapable || probe.ActiveBackend != "lvm_thin_delta" || len(probe.Candidates) != 3 {
		t.Fatalf("unexpected Linux ProbeCBT result: %+v", probe)
	}

	// GetChangedBlocks + StreamBlocks with gzip compression & SHA-256 verification
	var delta protocol.ChangedBlocksResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/GetChangedBlocks", "secret-tok-1", protocol.ChangedBlocksRequest{
		DiskID:               "dsk-01",
		BaselineGenerationID: "gen-001",
		TargetGenerationID:   "gen-002",
	}, &delta); st != "0" {
		t.Fatalf("GetChangedBlocks failed: %s", st)
	}
	if !delta.ContinuityValid || len(delta.Extents) != 3 || delta.ChangedBytes != 2*1024*1024 {
		t.Fatalf("unexpected delta response: %+v", delta)
	}

	streamReqBytes, _ := json.Marshal(protocol.StreamBlocksRequest{
		SessionID:    "rpl-stream-1",
		JobID:        "job-1",
		DiskID:       "dsk-01",
		SnapshotRef:  "dsk-01",
		GenerationID: "gen-002",
		CompressGzip: true,
		Extents:      delta.Extents,
	})
	frame, _ := protocol.EncodeGRPCFrame(streamReqBytes, false)
	httpReq, _ := http.NewRequest(http.MethodPost, ts.URL+"/p2v.agent.v1.AgentControlService/StreamBlocks", bytes.NewReader(frame))
	httpReq.Header.Set("Content-Type", protocol.ContentTypeGRPCJSON)
	httpReq.Header.Set("Authorization", "Bearer secret-tok-1")
	httpResp, err := ts.Client().Do(httpReq)
	if err != nil {
		t.Fatalf("StreamBlocks request failed: %v", err)
	}
	defer httpResp.Body.Close()

	chunkCount := 0
	var totalBytes uint64
	for {
		rawFrame, err := protocol.ReadGRPCFrame(httpResp.Body)
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatalf("ReadGRPCFrame error: %v", err)
		}
		var chunk protocol.BlockChunk
		if err := json.Unmarshal(rawFrame, &chunk); err != nil {
			t.Fatalf("unmarshal chunk: %v", err)
		}
		decoded, err := base64.StdEncoding.DecodeString(chunk.DataB64)
		if err != nil {
			t.Fatalf("base64 decode: %v", err)
		}
		if cbt.SHA256Hex(decoded) != chunk.Checksum {
			t.Fatalf("chunk checksum mismatch at offset %d", chunk.Offset)
		}
		totalBytes += chunk.Length
		chunkCount++
	}
	if chunkCount != 3 || totalBytes != 2*1024*1024 {
		t.Fatalf("expected 3 chunks totaling 2MiB, got %d chunks (%d bytes)", chunkCount, totalBytes)
	}

	// 2. Windows simulated agent multi-backend selection
	winEng := cbt.NewEngine(true, "vss_block_hash_diff", "Windows")
	winProbe := winEng.ProbeCBT("vss_block_hash_diff")
	if !winProbe.CBTCapable || winProbe.ActiveBackend != "vss_block_hash_diff" || len(winProbe.Candidates) != 2 {
		t.Fatalf("unexpected Windows ProbeCBT: %+v", winProbe)
	}
}

func TestPhase3ReplicationServiceCompatibility(t *testing.T) {
	eng := cbt.NewEngine(true, "auto", "Linux")
	srv := New(Config{AgentID: "agt-p3"}, eng)
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	var startResp protocol.StartReplicationResponse
	if st := callUnaryGRPC(t, ts, "/p2v.replication.v1.ReplicationService/StartReplication", "", protocol.StartReplicationRequest{
		JobID:         "job-p3",
		SourceDiskID:  "dsk-1",
		DiskSizeBytes: 1048576,
		GenerationID:  "gen-1",
	}, &startResp); st != "0" {
		t.Fatalf("StartReplication failed: %s", st)
	}
	var verifyResp protocol.VerifyReplicationResponse
	if st := callUnaryGRPC(t, ts, "/p2v.replication.v1.ReplicationService/Verify", "", protocol.ReplicationStatusRequest{
		SessionID: startResp.SessionID,
	}, &verifyResp); st != "0" || !verifyResp.Verified {
		t.Fatalf("Verify failed: st=%s resp=%+v", st, verifyResp)
	}
}

func TestExecuteScriptAndControlAgentRPCs(t *testing.T) {
	eng := cbt.NewEngine(true, "auto", "Linux")
	srv := New(Config{AgentID: "agt-ctrl-test", AuthToken: "ctrl-tok"}, eng)
	ts := httptest.NewServer(srv.Handler())
	defer ts.Close()

	// 1. ExecuteScript via gRPC
	var execResp protocol.ExecuteScriptResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/ExecuteScript", "ctrl-tok", protocol.ExecuteScriptRequest{
		ExecutionID:    "exe-001",
		ScriptKey:      "linux_cbt_probe",
		Interpreter:    "bash",
		Content:        "#!/usr/bin/env bash\necho CHECK_OK\n",
		TimeoutSeconds: 30,
	}, &execResp); st != "0" {
		t.Fatalf("ExecuteScript failed: %s", st)
	}
	if execResp.Status != "SUCCEEDED" || execResp.ExitCode != 0 || !execResp.Simulated {
		t.Fatalf("unexpected ExecuteScript response: %+v", execResp)
	}

	// 2. ControlAgent update_config switches CBT backend & heartbeat interval
	var ctrlResp protocol.ControlAgentResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/ControlAgent", "ctrl-tok", protocol.ControlAgentRequest{
		Action:                   "update_config",
		PreferredCBTBackend:      "lvm_thin_delta",
		HeartbeatIntervalSeconds: 30,
		LogLevel:                 "DEBUG",
	}, &ctrlResp); st != "0" {
		t.Fatalf("ControlAgent update_config failed: %s", st)
	}
	if !ctrlResp.Accepted || ctrlResp.ActiveCBTBackend != "lvm_thin_delta" || ctrlResp.HeartbeatIntervalSeconds != 30 {
		t.Fatalf("unexpected ControlAgent response: %+v", ctrlResp)
	}

	// 3. ControlAgent self_upgrade
	var upgResp protocol.ControlAgentResponse
	if st := callUnaryGRPC(t, ts, "/p2v.agent.v1.AgentControlService/ControlAgent", "ctrl-tok", protocol.ControlAgentRequest{
		Action:         "self_upgrade",
		BinaryURL:      "http://localhost:8000/api/v1/agents/binaries/glidestack-agent-linux-amd64",
		ExpectedSHA256: "abcdef123456",
	}, &upgResp); st != "0" || upgResp.Status != "UPGRADE_VERIFIED" {
		t.Fatalf("ControlAgent self_upgrade failed: st=%s resp=%+v", st, upgResp)
	}
}
