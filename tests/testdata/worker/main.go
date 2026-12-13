// A static Linux fixture makes it possible to test the isolated adapter
// without downloading a base image or installing an interpreter in it.
package main

import (
	"encoding/json"
	"net"
	"os"
	"strings"
	"syscall"
	"time"
)

func main() {
	var job struct {
		Instruction string `json:"instruction"`
	}
	checks := map[string]bool{
		"input":       json.NewDecoder(os.Stdin).Decode(&job) == nil,
		"user":        os.Geteuid() == 65534 && os.Getegid() == 65534,
		"environment": true,
	}
	for _, variable := range os.Environ() {
		if strings.HasPrefix(variable, "BOTARCH_") {
			checks["environment"] = false
		}
	}
	interfaces, err := net.Interfaces()
	checks["loopback"] = err == nil && len(interfaces) == 1 && interfaces[0].Flags&net.FlagLoopback != 0
	status, err := os.ReadFile("/proc/self/status")
	checks["no_new_privileges"] = err == nil && strings.Contains(string(status), "NoNewPrivs:\t1\n")
	checks["no_capabilities"] = strings.Contains(string(status), "CapEff:\t0000000000000000\n")
	var fs syscall.Statfs_t
	checks["readonly"] = syscall.Statfs("/", &fs) == nil && fs.Flags&1 != 0 // ST_RDONLY
	checks["scratch"] = os.WriteFile("/tmp/test", []byte("ok"), 0600) == nil
	if job.Instruction == "wait" {
		time.Sleep(time.Minute)
	}
	if err := json.NewEncoder(os.Stdout).Encode(map[string]any{"isolated": job.Instruction, "checks": checks}); err != nil {
		os.Exit(1)
	}
}
