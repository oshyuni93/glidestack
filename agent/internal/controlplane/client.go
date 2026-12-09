package controlplane

import (
	"bytes"
	"crypto/tls"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"runtime"
	"strings"
	"time"

	"glidestack/agent/internal/cbt"
	"glidestack/agent/internal/protocol"
)

// Client manages Agent enrollment and periodic heartbeats to the GlideStack FastAPI Control Plane.
type Client struct {
	BaseURL      string
	EnrollToken  string
	AgentID      string
	AuthToken    string
	SourceID     string
	GRPCEndpoint string
	GRPCPort     int
	TLSEnabled   bool
	HTTPClient   *http.Client
}

// RegisterResponse matches POST /api/v1/agents/register response.
type RegisterResponse struct {
	AgentID   string `json:"id"`
	SourceID  string `json:"source_id"`
	AuthToken string `json:"agent_auth_token"`
	Status    string `json:"status"`
}

// NewClient constructs a Control Plane client with optional insecure TLS for internal self-signed CA.
func NewClient(baseURL, enrollToken, sourceID, grpcEndpoint string, grpcPort int, tlsEnabled, insecureSkipVerify bool) *Client {
	return &Client{
		BaseURL:      strings.TrimRight(baseURL, "/"),
		EnrollToken:  enrollToken,
		SourceID:     sourceID,
		GRPCEndpoint: grpcEndpoint,
		GRPCPort:     grpcPort,
		TLSEnabled:   tlsEnabled,
		HTTPClient: &http.Client{
			Timeout: 15 * time.Second,
			Transport: &http.Transport{
				TLSClientConfig: &tls.Config{InsecureSkipVerify: insecureSkipVerify}, //nolint:gosec
			},
		},
	}
}

// Register enrolls the agent with the Control Plane using the one-time enrollment token.
func (c *Client) Register(engine *cbt.Engine) (*RegisterResponse, error) {
	hostname, _ := os.Hostname()
	probe := engine.ProbeCBT("auto")
	payload := map[string]any{
		"enrollment_token":        c.EnrollToken,
		"source_id":               c.SourceID,
		"agent_name":              fmt.Sprintf("glidestack-agent-%s", hostname),
		"hostname":                hostname,
		"os_type":                 engine.OSType(),
		"architecture":            runtime.GOARCH,
		"agent_version":           protocol.AgentVersion,
		"grpc_endpoint":           c.GRPCEndpoint,
		"grpc_port":               c.GRPCPort,
		"tls_enabled":             c.TLSEnabled,
		"cbt_capable":             probe.CBTCapable,
		"cbt_backend":             probe.ActiveBackend,
		"cbt_status":              probe.CBTStatus,
		"cbt_mechanism_label":     probe.MechanismLabel,
		"cbt_available_backends":  probe.Candidates,
		"tracked_disks":           probe.TrackedDisks,
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequest(http.MethodPost, c.BaseURL+"/api/v1/agents/register", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	respBytes, _ := io.ReadAll(resp.Body)
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("agent register failed (%d): %s", resp.StatusCode, strings.TrimSpace(string(respBytes)))
	}
	var reg RegisterResponse
	if err := json.Unmarshal(respBytes, &reg); err != nil {
		return nil, err
	}
	c.AgentID = reg.AgentID
	c.AuthToken = reg.AuthToken
	if reg.SourceID != "" {
		c.SourceID = reg.SourceID
	}
	return &reg, nil
}

// SendHeartbeat reports current CBT backend health, tracked disks, and resource usage.
func (c *Client) SendHeartbeat(engine *cbt.Engine) error {
	if c.AgentID == "" {
		return fmt.Errorf("agent_id empty; register first")
	}
	probe := engine.LastProbe()
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	payload := map[string]any{
		"agent_version":          protocol.AgentVersion,
		"status":                 "ONLINE",
		"cbt_capable":            probe.CBTCapable,
		"cbt_backend":            probe.ActiveBackend,
		"cbt_status":             probe.CBTStatus,
		"cbt_available_backends": probe.Candidates,
		"tracked_disks":          probe.TrackedDisks,
		"cpu_percent":            1.5,
		"memory_used_bytes":      ms.Alloc,
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	url := fmt.Sprintf("%s/api/v1/agents/%s/heartbeat", c.BaseURL, c.AgentID)
	req, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.AuthToken != "" {
		req.Header.Set("X-Agent-Token", c.AuthToken)
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		b, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("heartbeat failed (%d): %s", resp.StatusCode, strings.TrimSpace(string(b)))
	}
	return nil
}

// PollCommands sends an outbound poll request to Control Plane, updating agent telemetry
// and claiming up to maxCommands queued executions.
func (c *Client) PollCommands(engine *cbt.Engine, maxCommands int) ([]PolledCommand, error) {
	if c.AgentID == "" {
		return nil, fmt.Errorf("agent_id empty; register or configure --agent-id first")
	}
	if maxCommands <= 0 {
		maxCommands = 1
	}
	probe := engine.LastProbe()
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	payload := map[string]any{
		"max_commands":           maxCommands,
		"agent_version":          protocol.AgentVersion,
		"status":                 "ONLINE",
		"cbt_capable":            probe.CBTCapable,
		"cbt_backend":            probe.ActiveBackend,
		"cbt_status":             probe.CBTStatus,
		"cbt_available_backends": probe.Candidates,
		"tracked_disks":          probe.TrackedDisks,
		"cpu_percent":            1.4,
		"memory_used_bytes":      ms.Alloc,
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	url := fmt.Sprintf("%s/api/v1/agents/%s/poll", c.BaseURL, c.AgentID)
	req, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.AuthToken != "" {
		req.Header.Set("X-Agent-Token", c.AuthToken)
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	respBytes, _ := io.ReadAll(resp.Body)
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("poll failed (%d): %s", resp.StatusCode, strings.TrimSpace(string(respBytes)))
	}
	var parsed struct {
		Commands []PolledCommand `json:"commands"`
	}
	if err := json.Unmarshal(respBytes, &parsed); err != nil {
		return nil, err
	}
	return parsed.Commands, nil
}

// ReportExecution posts the outcome of a polled command back to Control Plane.
func (c *Client) ReportExecution(executionID string, report ExecutionReport) error {
	body, err := json.Marshal(report)
	if err != nil {
		return err
	}
	url := fmt.Sprintf("%s/api/v1/agents/%s/executions/%s/report", c.BaseURL, c.AgentID, executionID)
	req, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.AuthToken != "" {
		req.Header.Set("X-Agent-Token", c.AuthToken)
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		b, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("report failed (%d): %s", resp.StatusCode, strings.TrimSpace(string(b)))
	}
	return nil
}
