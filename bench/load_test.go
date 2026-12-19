package main

import (
	"bufio"
	"bytes"
	"io"
	"net/http"
	"strings"
	"testing"
)

func TestReaders(t *testing.T) {
	for _, buf := range []*bytes.Buffer{nil, new(bytes.Buffer)} {
		for _, test := range []struct {
			wire, want string
			truncated  bool
		}{
			{"Content-Length: 4\r\n\r\ntest", "test", false},
			{"Content-Length: 0\r\n\r\n", "", false},
			{"Transfer-Encoding: chunked\r\n\r\n3\r\nABC\r\n0\r\n\r\n", "ABC", false},
			{"Content-Length: 5\r\n\r\nAB", "AB", true},
		} {
			r := bufio.NewReader(strings.NewReader("HTTP/1.1 200 OK\r\n" + test.wire))
			response, err := http.ReadResponse(r, nil)
			if err != nil {
				t.Fatal(err)
			}
			got, err := readBody(response.Body, buf)
			response.Body.Close()
			if string(got) != test.want || (test.truncated && err != io.ErrUnexpectedEOF) || (!test.truncated && err != nil) {
				t.Fatalf("%q: %q %v", test.wire, got, err)
			}
		}
	}
}
