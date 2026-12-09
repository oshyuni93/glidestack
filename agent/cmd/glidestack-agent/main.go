package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"glidestack/agent/internal/cbt"
	"glidestack/agent/internal/controlplane"
	"glidestack/agent/internal/protocol"
	"glidestack/agent/internal/server"
)

func main() {
	var (
		mode               = flag.String("mode", "poll", "Communication mode: poll (outbound pull only, recommended) | hybrid (poll + gRPC listener) | push (gRPC listener only)")
		listenAddr         = flag.String("listen", "0.0.0.0:50052", "gRPC listen address (used in hybrid/push mode)")
		advertiseAddr      = flag.String("advertise", "", "Advertised gRPC host:port for Control Plane callbacks")
		controlPlaneURL    = flag.String("control-plane", "", "GlideStack Control Plane base URL (e.g. http://10.0.0.10:8000)")
		enrollToken        = flag.String("enroll-token", "", "One-time enrollment token from GlideStack UI/API")
		sourceID           = flag.String("source-id", "", "Associated SourceServer ID")
		agentID            = flag.String("agent-id", "", "Explicit Agent ID (auto-assigned on register if empty)")
		authToken          = flag.String("auth-token", "", "Static agent token (overridden by enrollment)")
		cbtBackend         = flag.String("cbt-backend", "auto", "Preferred CBT backend (auto|dm-era|lvm_thin_delta|blksnap|windows_cbt_filter|vss_block_hash_diff)")
		pollSec            = flag.Int("poll-interval", 2, "Outbound command poll interval in seconds")
		heartbeatSec       = flag.Int("heartbeat-interval", 15, "Heartbeat interval in seconds")
		tlsCert            = flag.String("tls-cert", "", "Path to agent TLS server certificate")
		tlsKey             = flag.String("tls-key", "", "Path to agent TLS private key")
		tlsCA              = flag.String("tls-ca", "", "Path to CA certificate for mTLS client verification")
		insecureSkipVerify = flag.Bool("insecure-skip-verify", true, "Skip TLS verify when calling internal Control Plane")
		simulate           = flag.Bool("simulate", false, "Run with deterministic multi-backend CBT simulator")
		simulateOS         = flag.String("simulate-os", "", "Simulated OS type (Linux or Windows) when --simulate is set")
		probeOnly          = flag.Bool("probe-only", false, "Print CBT multi-backend probe JSON and exit")
		showVersion        = flag.Bool("version", false, "Print agent version and exit")
	)
	flag.Parse()

	if *showVersion {
		fmt.Printf("glidestack-agent %s\n", protocol.AgentVersion)
		return
	}

	runMode := strings.ToLower(strings.TrimSpace(*mode))
	if runMode == "" {
		runMode = "poll"
	}
	// If invoked with --listen only and no --control-plane, run gRPC listener so standalone tests work seamlessly.
	if *controlPlaneURL == "" && runMode == "poll" {
		runMode = "push"
	}

	engine := cbt.NewEngine(*simulate, *cbtBackend, *simulateOS)

	if *probeOnly {
		res := engine.ProbeCBT(*cbtBackend)
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		_ = enc.Encode(res)
		return
	}

	effectiveAgentID := *agentID
	if effectiveAgentID == "" {
		h, _ := os.Hostname()
		effectiveAgentID = "agt-" + strings.ToLower(h)
	}

	srvCfg := server.Config{
		AgentID:     effectiveAgentID,
		ListenAddr:  *listenAddr,
		AuthToken:   *authToken,
		TLSCertFile: *tlsCert,
		TLSKeyFile:  *tlsKey,
		TLSCACert:   *tlsCA,
	}
	agentSrv := server.New(srvCfg, engine)

	stopLoops := make(chan struct{})
	if *controlPlaneURL != "" {
		adv := *advertiseAddr
		if adv == "" && runMode != "poll" {
			adv = *listenAddr
		}
		port := 50052
		if idx := strings.LastIndex(adv, ":"); idx >= 0 {
			if p, err := strconv.Atoi(adv[idx+1:]); err == nil {
				port = p
			}
		}
		cp := controlplane.NewClient(
			*controlPlaneURL,
			*enrollToken,
			*sourceID,
			adv,
			port,
			*tlsCert != "" && *tlsKey != "",
			*insecureSkipVerify,
		)
		cp.AgentID = effectiveAgentID
		cp.AuthToken = *authToken

		if *enrollToken != "" {
			reg, err := cp.Register(engine)
			if err != nil {
				log.Printf("[WARN] Initial Control Plane registration failed: %v", err)
			} else {
				log.Printf("[INFO] Registered with GlideStack Control Plane: agent_id=%s source_id=%s mode=%s", reg.AgentID, reg.SourceID, runMode)
				if reg.AuthToken != "" {
					agentSrv.SetAuthToken(reg.AuthToken)
				}
			}
		}

		if runMode == "poll" || runMode == "hybrid" {
			poller := controlplane.NewPoller(cp, engine, time.Duration(*pollSec)*time.Second)
			go poller.Run(stopLoops)
		} else {
			go func() {
				interval := time.Duration(*heartbeatSec) * time.Second
				if interval < 2*time.Second {
					interval = 5 * time.Second
				}
				ticker := time.NewTicker(interval)
				defer ticker.Stop()
				for {
					select {
					case <-stopLoops:
						return
					case <-ticker.C:
						if err := cp.SendHeartbeat(engine); err != nil {
							log.Printf("[WARN] Heartbeat error: %v", err)
						}
					}
				}
			}()
		}
	}

	probe := engine.LastProbe()
	var httpSrv *http.Server
	if runMode == "hybrid" || runMode == "push" {
		var err error
		httpSrv, err = agentSrv.BuildHTTPServer()
		if err != nil {
			log.Fatalf("[FATAL] Failed to initialize gRPC server: %v", err)
		}
		log.Printf(
			"[INFO] GlideStack Native Go Agent %s listening on %s (mode=%s, os=%s, simulate=%v, active_cbt=%s, status=%s)",
			protocol.AgentVersion,
			*listenAddr,
			runMode,
			engine.OSType(),
			engine.IsSimulated(),
			probe.ActiveBackend,
			probe.CBTStatus,
		)
		go func() {
			var serveErr error
			if httpSrv.TLSConfig != nil {
				serveErr = httpSrv.ListenAndServeTLS("", "")
			} else {
				serveErr = httpSrv.ListenAndServe()
			}
			if serveErr != nil && serveErr != http.ErrServerClosed {
				log.Fatalf("[FATAL] Server terminated: %v", serveErr)
			}
		}()
	} else {
		log.Printf(
			"[INFO] GlideStack Native Go Agent %s running in pure Outbound POLL mode (no inbound port open; os=%s, simulate=%v, active_cbt=%s, status=%s)",
			protocol.AgentVersion,
			engine.OSType(),
			engine.IsSimulated(),
			probe.ActiveBackend,
			probe.CBTStatus,
		)
	}

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)
	<-sigCh
	close(stopLoops)
	log.Printf("[INFO] Shutting down GlideStack Agent gracefully...")
	if httpSrv != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = httpSrv.Shutdown(ctx)
	}
}
