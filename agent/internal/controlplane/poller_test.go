package controlplane

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"glidestack/agent/internal/cbt"
)

func TestOutboundPollerExecutesScriptAndControlCommands(t *testing.T) {
	var mu sync.Mutex
	queued := []PolledCommand{
		{
			ID:            "aex-poll-1",
			ExecutionType: "SCRIPT",
			Action:        "execute_script",
			ScriptKey:     "linux_cbt_probe",
			Interpreter:   "bash",
			ScriptContent: "#!/usr/bin/env bash\necho POLL_OK\n",
			Parameters:    map[string]any{"timeout_seconds": 30},
		},
		{
			ID:            "act-poll-2",
			ExecutionType: "CONTROL",
			Action:        "update_config",
			Parameters:    map[string]any{"preferred_cbt_backend": "lvm_thin_delta", "heartbeat_interval_seconds": 5},
		},
	}
	reports := map[string]ExecutionReport{}

	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Agent-Token") != "poll-secret" {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		mu.Lock()
		defer mu.Unlock()
		if r.URL.Path == "/api/v1/agents/agt-poll-1/poll" {
			var batch []PolledCommand
			if len(queued) > 0 {
				batch = append(batch, queued[0])
				queued = queued[1:]
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"commands": batch})
			return
		}
		if r.URL.Path == "/api/v1/agents/agt-poll-1/executions/aex-poll-1/report" {
			var rep ExecutionReport
			_ = json.NewDecoder(r.Body).Decode(&rep)
			reports["aex-poll-1"] = rep
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			return
		}
		if r.URL.Path == "/api/v1/agents/agt-poll-1/executions/act-poll-2/report" {
			var rep ExecutionReport
			_ = json.NewDecoder(r.Body).Decode(&rep)
			reports["act-poll-2"] = rep
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			return
		}
		http.NotFound(w, r)
	}))
	defer ts.Close()

	eng := cbt.NewEngine(true, "auto", "Linux")
	cp := NewClient(ts.URL, "", "src-1", "", 0, false, true)
	cp.AgentID = "agt-poll-1"
	cp.AuthToken = "poll-secret"

	poller := NewPoller(cp, eng, time.Second)
	poller.pollOnce()
	poller.pollOnce()

	mu.Lock()
	defer mu.Unlock()
	if len(reports) != 2 {
		t.Fatalf("expected 2 execution reports, got %d", len(reports))
	}
	if reports["aex-poll-1"].Status != "SUCCEEDED" || reports["aex-poll-1"].ExitCode != 0 {
		t.Fatalf("unexpected script report: %+v", reports["aex-poll-1"])
	}
	if reports["act-poll-2"].ResultPayload["active_cbt_backend"] != "lvm_thin_delta" {
		t.Fatalf("expected lvm_thin_delta after polled update_config, got %+v", reports["act-poll-2"])
	}
}
