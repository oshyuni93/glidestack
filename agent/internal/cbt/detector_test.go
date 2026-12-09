package cbt

import (
	"testing"

	"glidestack/agent/internal/protocol"
)

func TestSelectBackendPriorityAndPreference(t *testing.T) {
	cands := []protocol.CBTBackendCandidate{
		{Backend: "dm-era", Priority: 1, Available: false},
		{Backend: "lvm_thin_delta", Priority: 2, Available: true},
		{Backend: "blksnap", Priority: 3, Available: true},
	}
	active, ok := SelectBackend(cands, "auto")
	if !ok || active != "lvm_thin_delta" {
		t.Fatalf("expected lvm_thin_delta, got %s (ok=%v)", active, ok)
	}

	cands2 := []protocol.CBTBackendCandidate{
		{Backend: "dm-era", Priority: 1, Available: true},
		{Backend: "lvm_thin_delta", Priority: 2, Available: true},
		{Backend: "blksnap", Priority: 3, Available: true},
	}
	active2, ok2 := SelectBackend(cands2, "blksnap")
	if !ok2 || active2 != "blksnap" {
		t.Fatalf("expected preferred blksnap, got %s (ok=%v)", active2, ok2)
	}
}
