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

func check(ok bool) {
	if !ok {
		os.Exit(1)
	}
}

func main() {
	var job struct {
		Instruction string `json:"instruction"`
	}
	check(json.NewDecoder(os.Stdin).Decode(&job) == nil)
	check(os.Geteuid() == 65534 && os.Getegid() == 65534)
	for _, variable := range os.Environ() {
		check(!strings.HasPrefix(variable, "BOTARCH_"))
	}
	interfaces, err := net.Interfaces()
	check(err == nil && len(interfaces) == 1 && interfaces[0].Flags&net.FlagLoopback != 0)
	status, err := os.ReadFile("/proc/self/status")
	check(err == nil && strings.Contains(string(status), "NoNewPrivs:\t1\n"))
	check(strings.Contains(string(status), "CapEff:\t0000000000000000\n"))
	var fs syscall.Statfs_t
	check(syscall.Statfs("/", &fs) == nil && fs.Flags&1 != 0) // ST_RDONLY
	check(os.WriteFile("/tmp/test", []byte("ok"), 0600) == nil)
	if job.Instruction == "wait" {
		time.Sleep(time.Minute)
	}
	check(json.NewEncoder(os.Stdout).Encode(map[string]string{"isolated": job.Instruction}) == nil)
}
