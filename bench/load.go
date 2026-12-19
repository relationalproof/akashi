// Closed loop, one outstanding request per persistent TCP connection.
package main

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"runtime"
	"slices"
	"sync"
	"time"
)

type sample struct {
	Path, Body string
	JSON       *string
	Status     int
	wire       []byte
}
type config struct {
	Port, Clients, WarmMS, MeasureMS int
	Cases                            []sample
	Trace, Phases                    bool
	Meter, ReuseBody                 bool
}

func check(err error) {
	if err != nil {
		log.Fatal(err)
	}
}

// Keep response parsing, EOF validation and byte checks identical. Only
// the storage for the response body changes between the two readers.
func readBody(src io.Reader, buf *bytes.Buffer) ([]byte, error) {
	if buf == nil {
		return io.ReadAll(src)
	}
	buf.Reset()
	_, err := buf.ReadFrom(src)
	return buf.Bytes(), err
}

func main() {
	var cfg config
	check(json.NewDecoder(os.Stdin).Decode(&cfg))
	addr := fmt.Sprintf("127.0.0.1:%d", cfg.Port)
	for i, c := range cfg.Cases {
		if c.JSON != nil {
			cfg.Cases[i].wire = []byte(fmt.Sprintf("POST %s HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n%s",
				c.Path, addr, len(*c.JSON), *c.JSON))
			continue
		}
		cfg.Cases[i].wire = []byte("GET " + c.Path + " HTTP/1.1\r\nHost: " + addr + "\r\n\r\n")
	}
	ready := sync.WaitGroup{}
	ready.Add(cfg.Clients)
	gate := make(chan struct{})
	done := make(chan []int64, cfg.Clients)
	// Trace mode stores absolute start times and elapsed nanoseconds. Emit
	// both only after all requests finish, keeping trace I/O out of the run.
	type span [2]int64
	traces := make([][]span, cfg.Clients)
	// Phase traces join each socket to its peer by source port. The server
	// includes warmup requests, so retain the first measured ordinal too.
	type header [3]int64
	headers := make([]header, cfg.Clients)
	firstBytes := make([][]int64, cfg.Clients)
	var start, end time.Time
	for i := 0; i < cfg.Clients; i++ {
		go func(worker int) {
			index := worker
			conn, err := net.DialTimeout("tcp", addr, 3*time.Second)
			check(err)
			defer conn.Close()
			reader := bufio.NewReader(conn)
			var buf *bytes.Buffer
			if cfg.ReuseBody {
				buf = new(bytes.Buffer)
			}
			samples := make([]int64, 0, 200000/cfg.Clients*cfg.MeasureMS/1000)
			var spans []span
			if cfg.Phases {
				firstBytes[worker] = make([]int64, 0, cap(samples))
				headers[worker][0] = int64(conn.LocalAddr().(*net.TCPAddr).Port)
			}
			if cfg.Trace {
				spans = make([]span, 0, cap(samples))
			}
			ready.Done()
			<-gate
			check(conn.SetDeadline(end.Add(3 * time.Second)))
			for {
				c := cfg.Cases[index%len(cfg.Cases)]
				index++
				before := time.Now()
				_, err := conn.Write(c.wire)
				check(err)
				var first int64
				if cfg.Phases {
					_, err := reader.Peek(1)
					check(err)
					first = time.Now().UnixNano()
				}
				response, err := http.ReadResponse(reader, nil)
				check(err)
				body, err := readBody(response.Body, buf)
				check(err)
				check(response.Body.Close())
				after := time.Now()
				if response.StatusCode != c.Status || string(body) != c.Body || response.Close {
					log.Fatalf("%s: got %d %q close=%v", c.Path, response.StatusCode, body, response.Close)
				}
				if !after.Before(end) {
					break
				}
				if !before.Before(start) {
					ns := after.Sub(before).Nanoseconds()
					if cfg.Trace {
						if cfg.Phases {
							// Match both endpoints to the worker's realtime clock.
							// A deschedule can separate the two clocks in time.Now.
							ns = after.UnixNano() - before.UnixNano()
							firstBytes[worker] = append(firstBytes[worker], first)
							if len(spans) == 0 {
								headers[worker][1] = int64(index - worker - 1)
							}
						}
						spans = append(spans, span{before.UnixNano(), ns})
					} else {
						samples = append(samples, ns)
					}
				}
			}
			traces[worker] = spans
			done <- samples
		}(i)
	}
	ready.Wait()
	var initial, final runtime.MemStats
	if cfg.Meter {
		if cfg.WarmMS != 0 {
			log.Fatal("measure allocations in a separate client after warmup")
		}
		runtime.ReadMemStats(&initial)
	}
	start = time.Now().Add(time.Duration(cfg.WarmMS) * time.Millisecond)
	duration := time.Duration(cfg.MeasureMS) * time.Millisecond
	end = start.Add(duration)
	close(gate)
	var samples []int64
	var pending [][]int64
	// Check participation after the timed interval, before merging latencies.
	minCount, maxCount := -1, 0
	for range cfg.Clients {
		batch := <-done
		if minCount < 0 || len(batch) < minCount {
			minCount = len(batch)
		}
		maxCount = max(maxCount, len(batch))
		if cfg.Meter {
			pending = append(pending, batch)
		} else {
			samples = append(samples, batch...)
		}
	}
	if cfg.Meter {
		runtime.ReadMemStats(&final)
		for _, batch := range pending {
			samples = append(samples, batch...)
		}
	}
	if cfg.Trace {
		out := bufio.NewWriter(os.Stdout)
		for worker, spans := range traces {
			if cfg.Phases {
				headers[worker][2] = int64(len(spans))
				check(binary.Write(out, binary.LittleEndian, headers[worker]))
			}
			check(binary.Write(out, binary.LittleEndian, spans))
			if cfg.Phases {
				check(binary.Write(out, binary.LittleEndian, firstBytes[worker]))
			}
		}
		check(out.Flush())
		return
	}
	slices.Sort(samples)
	n := len(samples)
	if n == 0 {
		log.Fatal("no measurements")
	}
	result := map[string]any{
		"min_count": minCount, "max_count": maxCount,
		"p999_us": float64(samples[999*n/1000]) / 1000,
		"count":   n, "rps": float64(n) / duration.Seconds(),
		"p50_us": float64(samples[n/2]) / 1000, "p99_us": float64(samples[99*n/100]) / 1000,
	}
	if cfg.Meter {
		result["client_bytes"] = final.TotalAlloc - initial.TotalAlloc
		result["client_allocs"] = final.Mallocs - initial.Mallocs
		result["client_gc"] = final.NumGC - initial.NumGC
	}
	check(json.NewEncoder(os.Stdout).Encode(result))
}
