package protocol

import (
	"bytes"
	"compress/gzip"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
)

const (
	// ContentTypeGRPCJSON follows the gRPC HTTP/2 framing spec with JSON codec (air-gapped zero-dep interop).
	ContentTypeGRPCJSON = "application/grpc+json"
	MaxFrameBytes       = 64 * 1024 * 1024 // 64 MiB safety ceiling per gRPC frame
)

// EncodeGRPCFrame encodes a single gRPC Length-Prefixed-Message:
// [1 byte Compressed-Flag (0 or 1)][4 bytes Big-Endian Message-Length][Message bytes]
func EncodeGRPCFrame(payload []byte, useGzip bool) ([]byte, error) {
	flag := byte(0)
	body := payload
	if useGzip {
		var buf bytes.Buffer
		gz := gzip.NewWriter(&buf)
		if _, err := gz.Write(payload); err != nil {
			return nil, err
		}
		if err := gz.Close(); err != nil {
			return nil, err
		}
		body = buf.Bytes()
		flag = 1
	}
	if len(body) > MaxFrameBytes {
		return nil, fmt.Errorf("gRPC frame exceeds max limit (%d > %d)", len(body), MaxFrameBytes)
	}
	frame := make([]byte, 5+len(body))
	frame[0] = flag
	binary.BigEndian.PutUint32(frame[1:5], uint32(len(body)))
	copy(frame[5:], body)
	return frame, nil
}

// ReadGRPCFrame decodes the next 5-byte length-prefixed gRPC frame from r.
// Returns io.EOF cleanly when stream ends at a frame boundary.
func ReadGRPCFrame(r io.Reader) ([]byte, error) {
	var header [5]byte
	if _, err := io.ReadFull(r, header[:]); err != nil {
		return nil, err
	}
	compressed := header[0] == 1
	length := binary.BigEndian.Uint32(header[1:5])
	if length > MaxFrameBytes {
		return nil, fmt.Errorf("incoming gRPC frame exceeds max limit (%d)", length)
	}
	raw := make([]byte, length)
	if length > 0 {
		if _, err := io.ReadFull(r, raw); err != nil {
			return nil, err
		}
	}
	if compressed {
		gz, err := gzip.NewReader(bytes.NewReader(raw))
		if err != nil {
			return nil, err
		}
		defer gz.Close()
		return io.ReadAll(gz)
	}
	return raw, nil
}

// ReadUnaryRequest reads either a gRPC length-prefixed frame (Content-Type: application/grpc*)
// or a plain JSON body (for diagnostic HTTP calls) into target.
func ReadUnaryRequest(r *http.Request, target any) error {
	ct := r.Header.Get("Content-Type")
	var payload []byte
	var err error
	if len(ct) >= 16 && ct[:16] == "application/grpc" {
		payload, err = ReadGRPCFrame(r.Body)
		if err != nil && err != io.EOF {
			return err
		}
	} else {
		payload, err = io.ReadAll(io.LimitReader(r.Body, MaxFrameBytes))
		if err != nil {
			return err
		}
	}
	if len(bytes.TrimSpace(payload)) == 0 {
		return nil
	}
	return json.Unmarshal(payload, target)
}

// WriteUnaryResponse writes a gRPC length-prefixed response frame with standard gRPC status trailers/headers.
func WriteUnaryResponse(w http.ResponseWriter, resp any) {
	payload, err := json.Marshal(resp)
	if err != nil {
		WriteGRPCError(w, 13, fmt.Sprintf("marshal error: %v", err))
		return
	}
	frame, err := EncodeGRPCFrame(payload, false)
	if err != nil {
		WriteGRPCError(w, 13, err.Error())
		return
	}
	w.Header().Set("Content-Type", ContentTypeGRPCJSON)
	w.Header().Set("Grpc-Status", "0")
	w.Header().Set("Grpc-Message", "OK")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(frame)
}

// WriteGRPCError writes a gRPC status error frame.
func WriteGRPCError(w http.ResponseWriter, grpcCode int, message string) {
	w.Header().Set("Content-Type", ContentTypeGRPCJSON)
	w.Header().Set("Grpc-Status", fmt.Sprintf("%d", grpcCode))
	w.Header().Set("Grpc-Message", message)
	w.WriteHeader(http.StatusOK)
}

// WriteStreamFrame writes a single gRPC length-prefixed frame and flushes immediately.
func WriteStreamFrame(w http.ResponseWriter, msg any, useGzip bool) error {
	payload, err := json.Marshal(msg)
	if err != nil {
		return err
	}
	frame, err := EncodeGRPCFrame(payload, useGzip)
	if err != nil {
		return err
	}
	if _, err := w.Write(frame); err != nil {
		return err
	}
	if f, ok := w.(http.Flusher); ok {
		f.Flush()
	}
	return nil
}
