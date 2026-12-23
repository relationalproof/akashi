# Akashi

[![Stage: research preview](https://img.shields.io/badge/stage-research%20preview-8b5cf6)](#scope)
[![Rattle and AnTT](https://img.shields.io/badge/proofs-Rattle%20%2B%20AnTT-0f766e)](#what-the-proofs-cover)
[![Linux x86-64](https://img.shields.io/badge/platform-Linux%20x86--64-2563eb?logo=linux&logoColor=white)](#quick-start)
[![Benchmarks](https://img.shields.io/badge/benchmarks-Hono%20%7C%20Rust-b45309)](#benchmarks)

Akashi is an experimental HTTP framework written in [Rattle](https://github.com/anthropics/rattle). It pairs a small, Hono-inspired API with a compressed binary radix tree. A machine-checked proof shows that the tree returns the same first handler and captured bytes as a scan in registration order.

```rust
#![dialect(Rust)]

use akashi::{App, serve_workers};

fn main() -> std::io::Result<()> {
    let mut app = App::new();
    app.get("/health", |c| c.text("ok"));
    app.get("/api/:id", |c| c.json(&[("id", c.param("id").unwrap())]));
    app.post("/size", |c| c.text(&c.body.len().to_string()));
    serve_workers(&app.compile(), 2)
}
```

## Quick start

Use x86-64 Linux with AVX2. Clone [Rattle](https://github.com/anthropics/rattle) next to Akashi and follow its [compiler build instructions](https://github.com/anthropics/rattle/blob/main/rattle/README.md#building-from-source). We tested with [Rattle 3237c14](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). The local Bazel override expects the compiler at `../rattle/rattle/build/rattle`. The Makefile looks for Bazel 9.3.1 in that directory or on your PATH. Set `BAZEL` to override it.

Build and run the [example above](examples/hello/src/main.rt).

```sh
make hello
bazel-bin/examples/hello/hello
```

The server listens on 127.0.0.1 and prints its port. In another terminal, replace 12345 with that number.

```sh
curl -i 'http://127.0.0.1:12345/api/42?tab=info'
curl -i -d 'abc' http://127.0.0.1:12345/size
```

The first call returns `{"id":"42"}`. The second returns `3`, the body length in bytes. Stop the server with Ctrl+C.

To use Akashi in another Rattle binary in this workspace, add `"//:akashi"` and `"@rattle//library/std"` to its [Bazel dependencies](examples/hello/BUILD.bazel). Call `app.compile()` once. You can also call `service.request(Method::Post, "/size", b"abc")` directly with a path and body to test a handler without a socket.

## Try the demo

The [demo](cli/src/main.rt) adds middleware, wildcards, and four methods on the same path.

```sh
make build
bazel-bin/cli/akashi_cli demo --workers 4
```

Use the port printed by this process. The demo keeps no persistent state.

| Request | Response |
|---|---|
| `GET /api/42` | 200 with `{"id":"42","path":"/api/42"}` |
| `POST /api/42` with `abc` | 201 with `{"id":"42","bytes":"3"}` |
| `PUT /api/42` | 200 with the UTF-8 body or `binary` for invalid UTF-8 |
| `DELETE /api/42` | 200 with `{"deleted":"42"}` |
| `GET /api/blocked` | 403 from middleware |
| `GET /users/42/posts` | 200 with `fallback` from the wildcard route |

## Routing and middleware

- [App](src/app.rt) accepts static patterns and function pointers, including closures without captures. Invalid patterns panic during registration.
- Each `:name` captures one nonempty segment. For `/users/:id/posts/:post_id`, use `c.param("id")` and `c.param("post_id")`. Names must be unique within a pattern and contain only ASCII letters, digits, or underscores. Use separate patterns for named parameters and wildcards.
- A trailing `/*` captures the remaining path, including an empty suffix. For example, `/users/*` matches `/users` and `/users/` but excludes `/usersX`. Read the capture with `c.param("*")`.
- The router matches the path without the query string and preserves percent encoding. Each method has its own route table. The first matching route for that method wins. Handlers can read `c.method` and the raw bytes in `c.body`.
- Global middleware runs in registration order, including on 404 responses. Calling `next.run(c)` consumes the continuation. Return a response directly to skip subsequent middleware and the handler.
- The [JSON helper](src/json.rt) encodes objects with string keys and values. It escapes quotes, backslashes, and control characters.

### Built-in middleware

The [demo](cli/src/main.rt) uses all three [middleware functions](src/middleware.rt). Register CORS on the root app so it can handle preflight requests before routing to a group.

```rust
use akashi::middleware;

app.use_middleware(|c, next| middleware::cors("https://example.org", c, next));
app.group("/v1", |api| {
    api.use_middleware(middleware::request_id);
    api.use_middleware(middleware::logger);
    api.get("/health", |c| c.text("ok"));
});
```

- `request_id` assigns a sequence number shared by all workers of a compiled service. It starts at 1 and sets both `c.request_id` and the response header `X-Request-ID`. The incoming header remains available separately through `c.header("x-request-id")`.
- `logger` writes the ID, method, path without the query, status, and elapsed microseconds to standard error. It reports 0 if no request ID was assigned.
- `cors` allows one exact origin without credentials. A preflight succeeds with 204 when the requested GET, POST, PUT, or DELETE route exists and the requested headers are limited to `Content-Type` and `X-Request-ID`. Other preflights receive 403. Ordinary requests still reach the handler regardless of origin. Use a separate authorization check for protected operations. Register explicit OPTIONS handlers with `app.options(...)`.

Try a preflight against the demo.

```sh
curl -i -X OPTIONS http://127.0.0.1:12345/v1/users/42/posts/7 \
  -H 'Origin: https://example.org' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: Content-Type'
```

### Request data

Try the demo's grouped route with the port printed by the CLI.

```sh
curl -H 'X-Request-ID: demo' 'http://127.0.0.1:12345/v1/items/42?q=A+B%26C&tag=x&tag=y'
```

The response is `{"id":"42","q":"A B&C","tags":"2","request_id":"demo"}`. Add `-H 'X-Demo-Block: yes'` to get a 403 from the group's middleware.

| Context API | Behavior |
|---|---|
| `c.path` | Full path, including the group prefix |
| `c.raw_query` | Borrowed text after the first `?`, empty when absent |
| `c.query("q")` | First decoded value as `Option<String>` |
| `c.queries("tag")` | All decoded values in order as `Vec<String>` |
| `c.header("X-Request-ID")` | First value as a borrowed `Option<&str>`, ignoring ASCII case in the name |
| `c.headers("X-Tag")` | All matching values in order as `Vec<&str>`, preserving commas within a field |

[Query lookup](src/query.rt) is case-sensitive. Keys and values use form-style decoding, so `+` becomes a space and `%2B` becomes a literal plus. A key without a value yields an empty string. Malformed escapes stay literal. If decoding produces invalid UTF-8, the entire component keeps its original spelling. Both `service.dispatch` and `service.request` accept paths with queries. Direct calls supply no HTTP headers.

### Route groups

```rust
app.group("/v1", |api| {
    api.group("/users", |users| {
        users.get("/:id", |c| c.text(c.param("id").unwrap()));
    });
});
```

This registers `GET /v1/users/:id`. Use literal prefixes with a leading slash and no trailing slash, empty segments, query string, or captures. A route of `/` in the `/v1` group matches `/v1/`. Nested groups inherit their parents' middleware. Middleware runs from the root to the winning group, and only global middleware runs for unmatched requests.

Each group has a radix tree per method. Dispatch checks group prefixes in a linear pass and chooses the earliest registered match across all matching groups, including the root. `service.tree(method)` exposes only the root group's tree for router benchmarks.

### JSON requests and custom responses

The demo reads two path parameters and a JSON body, then returns a 201 response with an `X-Route` header.

```sh
curl -i -H 'Content-Type: application/json' -d '{"title":"First post"}' \
  http://127.0.0.1:12345/v1/users/42/posts/7
```

The response body is `{"user":"42","post":"7","title":"First post"}`. The demo registers this route with `api.post_json::<CreatePost>("/users/:id/posts/:post_id")`. Sending `{"title":false}` returns 400 with `{"error":"expected a string","field":"title"}`.

Implement [`JsonEndpoint`](src/validation.rt) to define the fields, decode an object into your type, and handle the validated value. Each `Field` has a name, a required flag, and one of these constraints.

| Field kind | Accepted values |
|---|---|
| `Text(min, max)` | A string with an inclusive length range in Unicode scalar values |
| `Integer(min, max)` | An integer in the inclusive i64 range, written without a decimal point or exponent |
| `Boolean` | `true` or `false` |

For text length checks, the validator first uses the bounds implied by the UTF-8 byte length. It counts Unicode scalar values when those bounds leave the result uncertain. The validator rejects duplicate declared fields and allows extra fields. Decode errors also return 400. To choose the response yourself, call `c.validated::<CreatePost>()` in a regular handler.

If a handler only needs a title, it can read that field and choose separate responses for malformed JSON and a missing or mistyped title.

```rust
use akashi::{Json, Response};

app.post("/title", |c| match c.json_field("title") {
    Ok(Some(Json::String(title))) => c.json(&[("title", title.as_ref())]),
    Ok(_) => Response::new(422, "expected a title string".to_string()),
    Err(_) => Response::new(400, "invalid JSON".to_string()),
});
```

- `akashi::valid_json(bytes)` checks UTF-8 and runs the [syntax recognizer](src/grammar.rt). The recognizer uses a fixed 64-byte array for closing delimiters and consumes each token as it arrives.
- [`c.body_json()`](src/body.rt) parses the body on demand, regardless of the media type. It returns `Result<Json<'a>, &'static str>` tied to the request body and accepts up to 64 nested containers. The decoder builds values during the syntax scan and discards partial results on error. UTF-8 checks, escape decoding, and number validation can revisit individual tokens. `Json::Number` retains the exact number text. Object entries retain their original order, including duplicates. `document.get("title")` returns the first match.
- [`c.json_field("title")`](src/body.rt) returns `Result<Option<Json<'a>>, &'static str>`. It builds only the first matching top-level value, comparing decoded keys just like `document.get("title")`. An explicit `null` gives `Ok(Some(Json::Null))`. A missing field or non-object root gives `Ok(None)`. Invalid JSON or UTF-8 anywhere in the body gives `Err`, even after a match. Each call scans the whole body, so use `body_json()` once for multiple fields. Use `post_json` for schema checks and duplicate field rejection.
- Plain keys, strings, and number literals borrow their bytes from the input. Escaped strings reserve up to the byte length between the quotes. The decoded text may be shorter, especially for Unicode escapes. Arrays and objects still allocate their containers. Call `document.into_owned()` to retain a `Json<'static>` after the request ends. A typed handler can also copy a single field, as the demo does for its title.
- **Migration from poc.3** — The payloads of `Json::String`, `Json::Number`, and object keys now use `Cow<'a, str>`. Use `Json::String(text.into())` to construct a string value. Use `text.as_ref()` to access the text after pattern matching. The `get` and `as_str` helpers are unchanged.
- Create a [response](src/response.rt) with `c.text(...)`, `c.json(...)`, or `Response::new(status, body)`. Existing callers that construct `Response` with a struct literal must switch to a constructor because the header list is private.
- `response.set_header(name, value)` replaces all matching values. `response.append_header(name, value)` adds another field. Both return a result and reject invalid names, control characters other than horizontal tabs, non-ASCII values, and server-managed framing headers. Set `Content-Type` to override the default. The server omits the body for 204 and 304 responses.
- `c.redirect("/v1/items/42")` returns a result containing a 302 response. `response.set_cookie("theme", "light")` appends a host-only cookie with `Path=/`, `HttpOnly`, and `SameSite=Lax`. Try `curl -i http://127.0.0.1:12345/v1/start` to see two separate `Set-Cookie` fields.

### Direct JSON output (experimental)

Use `App::post_json_into` when the handler can finish a string-valued JSON object in one call. As with `post_json_with`, the handler owns request decoding and validation. This example accepts an empty object and echoes the path parameter.

```rust
app.post_json_into("/echo/:id", &[], |c, out| {
    if c.body != b"{}" {
        return out.response(c.json_error("", "expected {}"));
    }
    out.send(200, &[("id", c.param("id").unwrap())], None).unwrap()
});
```

`out.send(status, fields, header)` consumes the destination. It accepts one optional checked header. Use `out.send_or_else(..., fallback)` for a dynamic header that may fail validation, or `out.response(response)` for an ordinary response with more headers. HTTP routes without middleware can write directly into the current output buffer. In-process requests and routes with middleware still produce an owned `Response` that middleware can inspect or modify.

The [Rason example](examples/rason/src/main.rt) uses `post_text_into` and `TextWriter` to write borrowed text before it expires. The [single-pass writer](bench/backfill/README.md) uses slice lengths to predict Content-Length, scans the strings once, and corrects the header if escaping adds bytes. When the byte count needs another decimal digit, the writer shifts the body one byte. A growing output buffer can allocate.

### Optional Rason decoder

Use [`akashi_rason::post_text`](adapters/rason/src/lib.rt) for a JSON object with one required string field and arbitrary metadata. Add `//adapters/rason:akashi_rason` alongside `//:akashi` and `@rattle//library/std` in your binary's Bazel dependencies. The [example](examples/rason/src/main.rt) runs the same post creation route as the CLI.

```rust
use akashi::{App, Context, Field, FieldKind, Response};
use akashi_rason::{TextEndpoint, post_text};

struct Greeting;

static FIELDS: [Field; 1] = [
    Field { name: "name", kind: FieldKind::Text(1, 40), required: true },
];

impl TextEndpoint for Greeting {
    fn fields() -> &'static [Field; 1] { &FIELDS }

    fn handle(c: &Context, name: &str) -> Response {
        c.json(&[("hello", name)])
    }
}

fn register(app: &mut App) {
    post_text::<Greeting>(app, "/greet");
}
```

The handler borrows plain text from the request. Escaped text uses temporary decoded storage. Both live through the handler call. The decoder validates skipped fields, limits nesting to 64 containers and checks length in Unicode scalar values. A malformed document takes precedence over a field error, even when the malformed bytes appear later. Duplicate keys for the declared field are compared after unescaping. OpenAPI uses the same field declaration.

For multiple fields, optional fields, numbers or booleans, use `App::post_json`. If you implement another decoder, `App::post_json_with(pattern, fields, handler)` checks the schema at registration and records it in OpenAPI. Your handler is responsible for validating each request. `Context::json_error(field, message)` creates the standard 400 response.

```sh
make rason-check
bazel-bin/examples/rason/rason_server
```

The example defaults to one worker and accepts 1–64. Run `bazel-bin/examples/rason/rason_server --workers 4` for four workers. See the [worker measurements](bench/latency/README.md#worker-scaling) for the throughput and latency trade-off.

The first adapter build fetches [Rason 93c85bd](https://github.com/relationalproof/rason/tree/93c85bdb6801a0bb4bedeec4702e3f96acafa4e6) and applies a [patch](adapters/rason/direct.patch) for depth limits and token inspection to the Bazel dependency. The default CLI and core tests do not require Rason. Akashi's native JSON grammar proof does not cover the adapter. See the [compatibility tests and HTTP results](bench/single/README.md).

### Export OpenAPI

Call [`app.openapi("My API", "1.0.0")`](src/openapi.rt) before `app.compile()` to obtain a `Result<String, &'static str>`. Export the demo without starting a server.

```sh
make build
bazel-bin/cli/akashi_cli openapi > /tmp/akashi-openapi.json
```

The [OpenAPI 3.1](https://spec.openapis.org/oas/v3.1.0.html#paths-object) document includes group prefixes, required path parameters, methods, and JSON request schemas for `post_json`. Handler responses have a generic description. Typed endpoints also document a 400 response. Custom decoding rules, duplicate keys, and middleware behavior are outside the generated schema.

A wildcard can match zero or more segments. The exporter records these routes in `x-akashi-wildcards`. Equivalent path templates must use the same parameter names across methods. Conflicting names and literal braces in ordinary paths return an error. For duplicate registrations of one method and template, the first one wins.

## What the proofs cover

| Component | Checked property |
|---|---|
| [Radix router](src/router.rt) | Building and searching the index preserves the [linear specification](specs/Lib.antt) for arbitrary typed route tables, paths, and depth limits. |
| [Group selection](proofs/Lib.antt) | Each compiled group contributes its first hit if the prefix matches at a path boundary. The selected handler has the lowest registration ID among those hits. |
| [Multi-segment matching](specs/Lib.antt) | After the literal prefix, the matcher checks each literal and nonempty parameter segment against the byte-level specification. |
| [HTTP parser](src/parser.rt) | The head boundary, path and query split, header fields, ASCII case comparisons, and decimal lengths follow the [AnTT byte-level specification](specs/Http.antt). After an incomplete scan, resuming from the returned delimiter state preserves the boundary for any suffix. |
| [JSON syntax](src/grammar.rt) | Tokenization, number syntax, string escapes, surrogate pairing, and container structure agree with the [AnTT grammar](specs/Json.antt) with a 64-container nesting limit. |
| [Unicode escape decoding](src/grammar.rt) | Hexadecimal digit values, four-digit UTF-16 code units, and conversion of single units or surrogate pairs to scalar values agree with the [AnTT specification](specs/Json.antt). The scalar result is bounded by U+10FFFF. |
| Body framing | A ready frame ends at the header offset plus the declared body length, within the available bytes. Incomplete and oversized frames are distinct. |

The [partition proof](proofs/Lib.antt) shows that every matching prefix agrees with the request at each constrained bit. Short prefixes stay in both branches. The router falls back to a linear scan for small leaves, excessive duplication, indistinguishable prefixes, or exhausted depth. The default depth limit is 64.

Rattle checks the total functions and their [loop invariants](proofs/Invariants.antt) under its toolchain and resource assumptions. The specifications describe a subset of HTTP/1.1. The JSON proof covers the Boolean syntax result. The loop invariant relates the active prefix of the fixed array to the list of delimiters in the grammar and bounds its depth by 64. Tests compare both the decoded tree and single-field lookups against a separate recursive parser that shares the escape decoder. Pattern registration, ID assignment, named capture access, query decoding, UTF-8 validation, token spans, building the complete JSON tree, field validation, OpenAPI generation, middleware, response encoding, socket I/O, and scheduling rely on tests for functional correctness.

## Scope

**Use only with trusted local traffic.** Rattle is a research preview. Akashi does not provide TLS or full HTTP conformance.

The [runtime](src/runtime.rt) uses 1–64 workers, one by default. Each worker has a loopback listener, an epoll instance, and its own connection table. Linux distributes connections using SO_REUSEPORT. A blocked writer retains unsent bytes and pauses reads. Each worker records successful reads and writes at the end of the current epoll batch. Readiness alone does not refresh an idle connection. Workers check for 10 seconds of inactivity once per second and reject client descriptors at or above 4096. A slow handler can delay the timestamp for other connections in its batch.

Each connection keeps its own [decoder](src/http.rt). It scans only newly arrived bytes for the end of the header block. The parser borrows field names, values, and connection tokens directly from the input buffer without heap allocation. When a body arrives in fragments, the decoder retains offsets into that buffer. Buffer growth, decoded query values, collections, and responses can still allocate. The decoder resets before dispatching the next pipelined request. Tests cover the integration of the scanner and body framing with the socket loop.

The HTTP layer supports HTTP/1.1 keep-alive and pipelining with these limits.

- Requests must include exactly one nonempty `Host` header. The request line and headers together can occupy up to 8 KiB (431 above that limit).
- POST and PUT require `Content-Length`, even for an empty body (411 if missing). DELETE and OPTIONS allow an optional body with a declared length. GET accepts only an empty body.
- Bodies can contain up to 64 KiB (413 above that limit). The server rejects duplicate lengths, `Transfer-Encoding`, and `Expect` with 400 and closes the connection.

## Tests

```sh
make test         # Rattle unit tests
make check        # Unit tests, socket regressions, and HTTP comparisons
make rason-check  # Optional adapter tests and native HTTP response comparison
make mutations    # Verify that 31 deliberate defects fail proof checking
make verify       # Core checks, proof mutations and key lookups at four table sizes
```

For `make check`, install Python 3, Go 1.22 or later, a Rust 2024 toolchain, Node.js, and npm. The first run installs the pinned Hono and Bun packages and builds the [Rust comparison servers](bench/rust/Cargo.toml) and [load client](bench/client/Cargo.toml) with their checked-in Cargo lockfiles. Set `CARGO` to select a Cargo executable.

The [client tests](tests/load_clients.py) check the exact POST requests emitted by Go and Rust and verify that both clients reject a wrong status, an incorrect body and an unexpected connection close. The paced tests hold a warmup response past the measurement window and check that overdue requests finish and that a second socket can make independent progress.

The [integration tests](tests/runtime.py) cover the standalone example, OpenAPI export, CORS preflights, cross-worker request IDs, access logs, 200 seeded JSON round trips, redirects, repeated cookies, body limits, request fragmentation, pipelining under backpressure, 257 persistent connections with interleaved complete and partial POST bodies, idle cleanup, descriptor reuse, and worker distribution. The [mutation suite](tests/mutations.py) runs on temporary copies and checks that each change fails the expected proof.

## Benchmarks

[Load client comparison](bench/drivers/README.md) · [Sustained load](bench/sustained/README.md) · [Load and saturation](bench/saturation/README.md) · [Fixed-rate latency](bench/paced/README.md) · [JSON POST comparison](bench/posts.md) · [CPU and latency profiles](bench/profile.md) · [GET comparison](bench/comparison.md) · [Raw GET trials](bench/comparison.json) · [Router scaling](bench/scale.json) · [Original linear baseline](bench/RESULTS.md)

We measured GET requests against [Akashi 8637dc7](https://github.com/relationalproof/akashi/commit/8637dc712691393c5af10b812b6a3bb983c599cc) on a shared host with one worker per Akashi process. The trials cover two route layouts and one or 16 concurrent connections. These GET workloads use the root group. They do not measure nested groups, multi-parameter handlers, JSON decoding, or worker scaling. Other workloads were active during the trials, so differences from earlier runs cannot be attributed to individual code changes.

To benchmark your checkout, install `taskset` in addition to the test dependencies.

```sh
make scale
make bench ARGS="--rounds 4 --warm-ms 750 --measure-ms 1250"
python3 bench/report.py > bench/comparison.md
```

The [runner](bench/run.py) defaults to CPU 5 for each server and CPUs 8–13 for the Go client. Adjust with `--cpu` and `--clients-cpu`. Use `--out /tmp/akashi.json` to keep the checked-in HTTP results. In four rounds, each server runs once in each position.

Each workload mixes static hits, parameters, wildcard paths, and misses. The client checks every status and response body. The HTTP timings include client parsing and runtime overhead. Hono can collect multiple matches for middleware. Axum uses a fallback service for overlapping wildcards. The separate [scaling test](cli/src/scale.rt) compares Akashi's two lookup algorithms on fixed paths, checking every registered key before timing a repeated 128-request mix.

### Validated JSON POST requests

The [six-server report](bench/posts.md) compares Akashi with Hono on Node.js and Bun and three Rust frameworks. [Axum](https://docs.rs/axum/0.8.9/axum/) and [Ohkami](https://github.com/ohkami-rs/ohkami) use single-threaded Tokio. [Actix Web](https://actix.rs/docs/extractors/) uses one HTTP worker. All servers run on one logical CPU.

Each server handles `POST /v1/users/42/posts/7` without CORS, logging, or request IDs. Three requests out of four return 201. They use a short title, an escaped Unicode title, and a 1 KiB ASCII title. The fourth request sends a boolean title and returns 400.

- [Akashi f2e679a](https://github.com/relationalproof/akashi/commit/f2e679a) uses `post_json::<CreatePost>`. The [decoder](bench/strings/README.md) builds the full tree during the syntax scan and validates the title before dispatch.
- [Hono](bench/hono.mjs) uses `c.req.json()` and explicit field checks.
- [Axum](bench/rust/src/bin/akashi-axum.rs), [Ohkami](bench/rust/src/bin/akashi-ohkami.rs), and [Actix Web](bench/rust/src/bin/akashi-actix.rs) each use their own `Json<Value>` extractor and share [validation and response types](bench/rust/src/lib.rs).

The client checks every response status and body byte for byte. Before timing, it also checks the content type, the success header, malformed input, missing fields, non-object JSON, and a second pair of path parameters. The sample excludes duplicate keys and inputs exceeding Akashi's nesting limit.

The table shows medians across six rounds. See the report for throughput and p99 ranges, single-connection latency, and per-round wins.

| Server | Requests/s at 1 connection | Requests/s at 16 connections | p99 at 16 connections (µs) |
|---|---:|---:|---:|
| Akashi | 36,373.5 | 66,231.8 | 2,613.4 |
| Axum | 30,890.5 | 61,573.8 | 2,671.6 |
| Actix Web | 27,677.8 | 59,821.8 | 2,643.9 |
| Ohkami | 28,820.2 | 58,784.2 | 2,728.9 |
| Hono-Bun | 23,604.8 | 43,301.0 | 2,816.4 |
| Hono-Node | 16,537.8 | 30,068.5 | 3,296.9 |

Akashi had the highest median throughput and the lowest median p99 at both connection counts. At each connection count it led four of six rounds on each metric. With 16 connections its throughput ranged from 36,724.5 to 127,198.0 requests/s. Its median was 7.6% above Axum's. The median p99 gap to Actix Web was only 30.5 µs. The ranges overlap substantially, so this run cannot establish a stable ranking.

The [raw trials](bench/posts.json) include host load, versions, the measured revision, and SHA-256 hashes of the executables. The Akashi binary matches the one in the [three-build profile](bench/strings/profile.json). Each server runs once in each position over six rounds. Shared-host load varies, so check the throughput ranges in the report. These measurements include client and HTTP overhead. Host load differed from the [earlier comparison](https://github.com/relationalproof/akashi/blob/v0.1.0-poc.7/bench/posts.md), so changes between runs cannot isolate the effect of the parser.

Use Go and `taskset` as described above. The [report generator](bench/posts_report.py) checks the rotation order, counts, percentile ordering, and medians before rendering the table.

```sh
make posts ARGS="--out /tmp/posts.json"
python3 bench/posts_report.py /tmp/posts.json
python3 bench/posts_report.py /tmp/posts.json --summary
```

### JSON POST at 64, 128 and 256 connections

The [high-concurrency comparison](bench/concurrency.md) uses the same six server executables and request mix as the 1- and 16-connection comparison. It rotates the order of both the servers and the connection counts. Each column below shows the median across six trials. Latency percentiles are measured by the client.

| Server | Req/s at 64 | Req/s at 128 | Req/s at 256 | p99 at 256 (µs) | p99.9 at 256 (µs) |
|---|---:|---:|---:|---:|---:|
| Akashi | 147,062.0 | 93,515.0 | 131,543.2 | 4,416.3 | 10,650.9 |
| Ohkami | 137,840.0 | 84,241.2 | 118,679.2 | 6,930.0 | 11,341.3 |
| Actix Web | 107,316.2 | 80,679.8 | 90,602.8 | 5,113.1 | 9,280.8 |
| Hono-Bun | 66,977.8 | 55,399.2 | 73,368.2 | 7,476.6 | 10,911.0 |
| Axum | 127,299.2 | 84,124.8 | 69,681.2 | 9,452.3 | 17,654.9 |
| Hono-Node | 64,037.5 | 29,465.2 | 38,864.5 | 12,242.8 | 23,619.4 |

Akashi had the highest median throughput at all three connection counts. At 256 connections it led four rounds on throughput and two on p99. Actix Web had the lowest median p99.9 at 256 connections. Axum had the lowest median p99 at both 64 and 128 connections. At 128 connections, Akashi's median p99 reached 8.86 ms, compared with Axum's 4.64 ms.

The [108 trials](bench/concurrency.json) cover 19,897,690 checked responses. The one-minute host load ranged from 21.2 to 66.8. The throughput dip at 128 connections appeared on several servers. These sequential runs on a shared host cannot establish its cause or a stable ranking. Compare throughput within a connection count. The low-concurrency run took place under different conditions.

```sh
make posts ARGS="--high --out /tmp/concurrency.json"
python3 -B bench/posts_report.py /tmp/concurrency.json
python3 -B bench/posts_report.py /tmp/concurrency.json --summary
```

### Two load clients at 256 connections

The [Go and Rust comparison](bench/cross/README.md) covers 11,955,363 responses across 72 trials using the poc.10 Akashi executable. Akashi ranked second by median throughput with both clients. Ohkami led with Go and Axum led with Rust. The lowest median p99.9 also changed hands, from Axum with Go to Ohkami with Rust.

| Load client | Akashi req/s | Leading req/s | Akashi p99.9 | Lowest p99.9 |
|---|---:|---:|---:|---:|
| Go | 90,338 | Ohkami 113,512 | 22.20 ms | Axum 18.57 ms |
| Rust | 104,868 | Axum 108,231 | 17.12 ms | Ohkami 11.41 ms |

The Rust client recorded a lower p99.9 for Akashi in five of six rounds. All six frameworks had lower median p99.9 with Rust. Each trial ran separately on a shared host, and the clients can change the offered load. See the [raw trials](bench/cross/servers.json) for the spread and the [two-build comparison](bench/cross/README.md#can-we-reproduce-the-p999-increase) for the effect of storing the first header inline.

```sh
make cross ARGS="--clients 256 --out /tmp/servers.json"
python3 -B bench/cross_report.py /tmp/servers.json
```

### Rason and JSON string scanning

The [single-pass adapter](bench/single/README.md) validates unknown fields and preserves native errors without restarting the decoder. At 256 connections it retired 30.9% fewer user instructions per request than the native CLI on the standard JSON POST mix. Relative to the [poc.14 fallback server](bench/depth/README.md), it retired 52.9% fewer on five types of rejected requests. The [first experiment](bench/rason/README.md) measured allocation costs and revealed the original difference in nesting limits.

With 256 connections, the [Rason example ranked first by median throughput](bench/single/README.md#six-server-comparison) with both clients in a six-server comparison. It led five of six rounds with each client. Axum had the lowest median p99.9 with Go and Ohkami had the lowest with Rust. The shared host had substantial load variation.

The public server now checks 32 bytes at a time when escaping JSON output and decoding escaped strings. Against poc.12, [paired instruction counts](bench/rason/simd.json) fell 3.5–3.6% in the standard workload at 256 connections. Throughput fell 6.4% with the Go client and rose 1.8% with Rust.

### Tail latency with mixed HTTP pipelines

In [192 single-worker trials](bench/fairness/README.md), deferring recently large socket reads helped when 24 single-request sockets shared the worker with eight pipelined sockets. Single-request p99.9 beat both stock controls in 11 of 16 rounds. At 128 sockets the effect varied between runs. Limiting reads to 2 KiB reduced total throughput by 36.8% to 42.2% in mixed traffic. Akashi keeps the 8 KiB limit and epoll order.

A [follow-up with 256 timed trials](bench/adaptive-scheduling/README.md) enabled priority scheduling only for 2–32 ready events. At 24 singles and eight pipelined connections, single-request p99.9 beat both stock controls in 4 of 16 rounds. Single-request throughput rose 6.3% against the first control, while total throughput fell 6.3%. At 128 connections, single-request p99 rose against both controls. The adaptive policy stays in the benchmark directory.

### Rason tail latency at 256 connections

In [two loopback experiments](bench/latency/README.md#cpu-placement-on-loopback), placing the load client and server on separate cores in the same L3 group improved throughput in all 64 pairs. The p99.9 fell in 29 of 32 pairs with Rust and 16 of 32 with Go. These results depend on the load client and CPU placement on this shared host.

With [four workers instead of one](bench/latency/README.md#worker-scaling), median paired throughput rose 113.1% with Go and 104.0% with Rust. Median paired p99.9 rose 48.3% and 16.9%, respectively. These runs held concurrency constant, so faster responses increased the request rate.

### Fixed-rate JSON latency

A [sweep from 10,000 to 300,000 scheduled requests/s](bench/saturation/README.md) checked 39,680,000 responses across 372 trials. Akashi had the lowest median p99.9 in 12 of 16 rate and CPU combinations among the servers tested at each rate. Axum led at 30,000 on both CPUs. The first rate at which a majority of Akashi trials met the overload criteria was 250,000 requests/s on CPU 14 and 200,000 on CPU 6. Its median p99.9 was already near 98 ms at 150,000 on both CPUs. Run `make saturation ARGS="--out /tmp/forward.json"` for the first sweep.

In [two six-server runs](bench/paced/README.md) at 10,000 and 30,000 scheduled requests per second, the single-worker Rason example had the lowest median p50 and p99 in all four comparisons. At 30,000, Akashi's median p99.9 was 3.70 ms in the first run and 3.25 ms in the repeat. Akashi led at that rate in the first run and Ohkami led in the repeat. Both runs used 256 loopback connections on a shared host. The client counts time spent waiting to send and drains all scheduled work.

An [epoll experiment](bench/paced/README.md#rechecking-epoll-before-sleeping) increased paired CPU time per request by 4.1–5.6% and reduced p99.9 in 6 of 16 pairs. Akashi keeps the original blocking wait.

Run `make paced ARGS="--out /tmp/akashi-paced.json"` and `python3 -B bench/paced_report.py /tmp/akashi-paced.json` to measure and check a new run.

### How the load client affects the ranking

The [three-client comparison](bench/drivers/README.md) ran Tokio, blocking sockets and Linux epoll against Akashi with Rason, Hono on Node and Bun, Axum, Ohkami and Actix Web. On single POSTs, Akashi led throughput in 16 of 18 rounds and had the lowest p99 in seven. Ohkami had the lowest median p99 with every client. With 95% batched traffic, Akashi led throughput in 15 of 15 rounds among the five servers that passed the pipeline checks.

The report includes a separate Axum TCP_NODELAY comparison. Run `make drivers OUT="$(mktemp -d)"` on a compatible Linux host.

### Single POSTs against Ohkami

In a [head-to-head follow-up](bench/duel/README.md), Akashi led throughput in 35 of 36 pairs and had lower p99 in 24. Tokio split p99 wins evenly. With the same scheduled arrivals, Akashi had lower p99 in 9 of 16 pairs measured from the due time and 12 of 16 measured from send. The report separates these shared-host results from a trace of 4 million requests.

Run `make duel OUT="$(mktemp -d)"` on a compatible Linux host with perf and TCP receive timestamps.

### Client CPU affinity

In the [worker placement study](bench/affinity/README.md), Akashi led throughput in 36 of 36 pairs against Ohkami and recorded lower p99 in 31. Pinning each Tokio client worker to one CPU reduced Akashi throughput by 14.1% relative to repeated pooled controls. The shared host had no isolated CPUs. The report separates socket write time from the delay between TCP arrival, task notification and client polling.

Run `make affinity OUT="$(mktemp -d)"` on Linux with perf and schedstat. Use `ARGS="--require-isolated"` to require Linux isolation masks for the selected CPUs and their SMT siblings.

### Client receive latency

The [receive study](bench/receive/README.md) matched 802,352 individual POSTs across 16 pairs of captures. In the slowest 0.1% of singles, all six Tokio workers were off CPU for 81.74% of post-callback time with ordinary reads and 90.28% with timestamped reads. Every timestamped single had reached the loopback receive path by callback completion. Observed latency differed between modes, so the report separates their results. The public worker is unchanged.

Run `make receive OUT="$(mktemp -d)"` on a compatible Linux host with perf and TCP receive timestamps.

### Scheduling and single-request latency

The [five-second replication](bench/turn-wait/README.md) tested 95% batched traffic on two CPU placements. A two-request cap passed both placements under ambient load and failed both with a busy SMT sibling. In separate traces of 635 single requests at or above p99.9, worker preemption covered at least half the client interval before callback completion in 202 cases. The time from callback completion through client validation accounted for 45.05% of total tail time. Akashi keeps its existing worker.

Run `make turn-wait OUT="$(mktemp -d)"` on a compatible Linux host with perf and SMT. The follow-up pins a busy loop to the server's sibling CPU.

### Limiting work per ready connection

In the [callback budget study](bench/turns/README.md), limiting each connection to four requests per turn roughly halved the batch CPU time ahead of single requests at 95% batched traffic. Compared with uncapped 9 KiB reads, single p99.9 fell 33.9% on CPU 14 and 1.9% on CPU 6. Batch p99.9 rose 26.9% on CPU 6. Neither a two-request nor a four-request cap passed on both CPUs at any tested mix. The public worker keeps its 8 KiB reads and existing dispatch order.

Run `make turns OUT="$(mktemp -d)"` to repeat the 160 timing trials and 24 separate callback traces.

### Mixed POST traffic

The [mixed traffic study](bench/mixed/README.md) varied the share of 1,152-byte POSTs sent in batches of eight on each persistent connection. The 9 KiB experiment met the throughput and win-count criteria at 90%, 95% and 100% batched traffic on both CPU placements. At 95%, median paired throughput rose by 31.11% and 23.17% on the two CPU placements using the smaller gain against either reference, but single-request p99.9 on one CPU rose to 3.764 ms from 2.912 and 2.740 ms in two runs of the default build.

At 100% batched, the larger buffer won every throughput comparison, but one stock repeat missed the reproducibility check. No share passed all checks on both CPUs. Akashi keeps its 8 KiB default. Run `make mixed OUT="$(mktemp -d)"` to repeat the experiment on a compatible Linux host.

### Socket batching

The [socket batching study](bench/socket-batch/README.md) tested a 9 KiB read buffer inspired by RattleWire's receive capacity experiments. For batches of eight 1,152-byte POSTs sent together, it halved the number of reads and writes. Median paired throughput rose 42.2% and server CPU time per request fell 17.3%. Batch p99 rose 5.2%.

**Akashi keeps its 8 KiB default.** With seven large POSTs per batch, the larger buffer lost throughput. With individually scheduled writes at 400,000 requests/s and pipeline depths 8, 16 and 32, it lowered CPU time per request in 8 of 18 comparisons and scheduled p99.9 in 4. Scheduler wait varied substantially across trials. Run `make socket-batch OUT="$(mktemp -d)"` on a compatible Linux host.

### Sustained load

In the [5–30 second JSON POST study](bench/sustained/README.md), Akashi met the 10 ms scheduled p99 target at 75,000 requests/s for 30 seconds on both CPU placements. With 64 persistent sockets and HTTP/1.1 pipeline depth 8, p99 was 7.25 and 8.87 ms. Each run also completed at least 99% of scheduled work by the deadline and kept up with at least 99% of the second half's volume. At depth 1, Akashi missed the target at 25,000 and 15,000 requests/s.

At 400,000/s and depth 8, the 20-second tests left 4.17 million and 3.57 million measured requests unfinished. Most of the slowest requests' time went to waiting for a prior reply to free a slot on the same connection. Akashi’s passing 30-second trial started at the lowest host load of the long runs. In 12 of the 14 missed pairs, client scheduling alone exceeded the latency budget on at least one CPU. The [raw data](bench/sustained/trials.json) includes every tested rate and both placements. Run `make sustained ARGS="--out /tmp/sustained.json"` on a compatible Linux host.

### Scheduled HTTP/1.1 pipelines

In a [cross-framework comparison of 64 persistent sockets](bench/window-cross/README.md), Akashi had the highest median full-run throughput and lowest median scheduled p99.9 across all 12 combinations of rate, depth and CPU, among the servers eligible at each depth. The comparison included Hono on Node.js and Bun, Axum with TCP_NODELAY, Actix Web and Ohkami. Ohkami passed the pipeline check only at depth 1. Akashi led on p99.9 in 59 of 64 matched rounds and on throughput in 58.

At 400,000 scheduled POSTs/s and depth 8, Akashi delivered 397,781 and 397,121 responses/s on the two CPU groups. It met the overload criteria in 2 of 10 trials, versus 11 of 12 at depth 1. These 250 ms windows measure short bursts on a shared host. The longer Akashi-only run below recorded substantially higher tail latency. Run `make window-cross ARGS="--out /tmp/window-cross.json"` to repeat the comparison.

The [sliding window experiment](bench/windows/README.md) compared 32, 64 and 256 sockets at depths 1, 4 and 8 with the same single-worker Akashi server. At 200,000 scheduled POSTs/s, 64 sockets at depth 4 had the lowest median p99.9 on both CPUs (3.70 and 4.20 ms). It beat both 256-socket depth-one controls in 14 of 20 pairs at the same total limit of 256 requests in flight.

At 400,000 scheduled POSTs/s, moving from depth 1 to 8 on 64 sockets reduced paired p99.9 by a median 78.9% and server CPU time per request by 37.8%. The deeper window still met the overload criteria in 9 of 20 trials. These shared-host results depend on the client's ability to send more than one request before a reply. Run `make windows ARGS="--out /tmp/windows.json"` for the 200,000 requests/s comparison.

### Pacing and worker placement

In [32 pairs on two CPU groups](bench/pacing/README.md), separating the pacing thread from the client's I/O workers lowered scheduled p99.9 in seven pairs. The client still shares its CPU pool by default. In a separate [six-server comparison with split client CPUs](bench/pacing/README.md#six-servers-with-a-separate-pacing-cpu), Akashi had the lowest median p99.9 at 10,000 scheduled requests per second. Axum led at 30,000.

With [fixed rates and four workers](bench/pacing/README.md#scheduled-load-with-multiple-workers), paired p99.9 fell 8.3% at 30,000 scheduled requests per second and 27.1% at 90,000 relative to one worker. Server CPU time per request rose 14.0% and 21.2%, respectively. These shared-host measurements include time queued before the socket write. Run `make paced-workers ARGS="--out /tmp/akashi-workers.json"` to repeat the worker comparison.

### Connection distribution across workers

An [experimental least-connections policy](bench/balance/README.md) distributed 256 sockets evenly across four workers in all 48 trials. The peak worker share of CPU time fell in 43 of 48 pairs. Scheduled p99.9 fell in 24 pairs and total CPU time per request fell in 20. At 90,000 scheduled requests per second, paired p99.9 fell 9.8% with a fixed payload per socket and rose 22.0% when each socket cycled through all four payloads. The default runtime keeps connections on the accepting worker.

### HTTP/1.1 pipelining

In the [pipeline comparison](bench/pipeline/README.md), Akashi had the highest throughput in all 21 rounds on one server CPU and 32 persistent connections. With 16 JSON POSTs per batch, Akashi reached a median 643,251 requests/s, up from 192,961 at depth 1. The p99 for a complete batch rose from 1.37 to 3.30 ms. Ohkami completed the sequential workload but returned only the first response in the deeper preflights.

In a [second sweep with Hyper flush aggregation](bench/pipeline/README.md#axum-with-hyper-flush-aggregation), Akashi and Axum both emitted one write per 16 requests in the socket trace. At that depth, median throughput was 821,987 requests/s for Akashi and 342,371 for Axum with aggregation enabled. Host load differed between the two sweeps.

In a [socket read experiment](bench/read-budget/README.md), Akashi with a 16 KiB buffer per worker reached one million validated responses per second in 18 of 20 full seconds. Each run used one server CPU, 32 loopback connections, and 32 JSON POSTs per batch. The slowest second completed 960,256 responses. The default runtime still uses an 8 KiB read buffer per connection.

In a [follow-up with adaptive reads](bench/adaptive/README.md), all four builds, including the unchanged default, cleared one million responses per second in all 20 measured seconds at depth 32. Host load fell during the sustained runs. In the short trials, the fixed 16 KiB worker buffer had higher median depth-32 throughput and lower single-request p99 than the adaptive version on both CPUs. Adaptive reads remain experimental.

### HTTP response encoding

The [response writer comparison](bench/response/README.md) found 17.8% lower paired CPU time for building and encoding JSON responses in isolation. At depth 32 the short HTTP trials showed 1.3% to 8.2% higher paired throughput across two server CPUs and two socket policies. Single-request results varied by CPU and run. No sustained trial reached two million responses per second.

The [poc.28 two-pass JSON study](bench/direct-output/README.md) measured zero allocations or resizes in 12 warmed sends. Decoding escaped text still allocated. Paired CPU time per complete in-process request increased by 0.3% to 6.3% across four cases. Across 72 HTTP trials against poc.27, the new path showed no consistent throughput gain. Direct output is opt-in.

With [single-pass JSON encoding](bench/backfill/README.md), server CPU time per request fell in 30 of 32 short HTTP pairs against poc.28. The median reduction was 3.8%. Throughput varied by CPU and socket policy. All 18 observed warmed sends avoided allocations and resizes, including six where escaping added a decimal digit to Content-Length.

In the [32-connection comparison](bench/backfill/README.md#framework-comparison), Akashi had the highest median JSON POST throughput among six server configurations with both load clients. Actix Web had the lowest median p99 with Go and Ohkami had the lowest with Rust. The results cover one busy loopback host.

### Socket setup and buffer reuse

Akashi now accepts nonblocking, close-on-exec sockets in one syscall. The change saves one `ioctl` per accepted connection. In [49,152 short connections](bench/transport/README.md#short-connections) the paired server CPU time per connection fell 3.1%. Persistent requests reuse the connection and see no further setup savings.

The [RattleWire evaluation](bench/transport/README.md) inspired two experiments with worker buffers. The [borrowed-buffer version](bench/borrowed/README.md) reduced median process RSS from 10,624 to 1,034 KiB after 1,024 clients each completed a POST. With every client waiting on the last byte, RSS fell from 10,624 to 2,318 KiB.

The borrowed build used less server CPU per request in 50 of 72 fixed-rate pairs. At 30,000 requests per second, scheduled p99.9 rose in all four CPU configurations. The [timing breakdown](bench/borrowed/README.md#scheduled-arrivals) includes client scheduling delays. Akashi keeps per-connection buffers by default.

In a [follow-up trace of 1.44 million requests](bench/timeline/README.md), only 8 of the 1,440 requests in the scheduled p99.9 tail also fell in the worker's slowest 0.1%. Preemption accounted for 88.86% of elapsed time in the worker tail. After subtracting observed off-CPU intervals from each request and selecting the tail again, writes accounted for 83.45% of the adjusted tail time. The probes run in disposable builds.

Akashi keeps `TcpStream.write`. In a [direct sendto experiment](bench/writes/README.md), the direct call had a lower switch-adjusted p99.9 than both runs of the standard build in 6 of 24 rounds. Without the probes, paired end-to-end p99.9 rose 11.6% with the Go client and 7.5% with Rust. The shared host showed substantial variation even between identical builds.

### Profiling Akashi

Akashi now trims optional whitespace during HTTP framing only when Host, Connection or Content-Length needs it. Every header still passes syntax validation. In [two comparisons with poc.11](bench/costs/README.md#deferring-whitespace-trimming), the new parser retired fewer user instructions in all 48 pairs. Median paired reductions were 2.7–2.8%. The p99.9 changes reversed direction between runs.

The [paired server cost report](bench/costs/README.md) compares poc.11 directly with Axum and Ohkami at 256 connections. Akashi used less server CPU in all 48 pairs and achieved higher throughput in 42. Against Ohkami, Akashi's paired p99.9 was 16.6% higher with the Go client and 10.5% higher with Rust. The shared host was under heavy load. The [original six-server comparison](bench/cross/README.md) used longer trials and a different schedule.

In a separate [GDB experiment](bench/costs/burst256.json), each server read and wrote once per request on warmed sockets. Akashi averaged 4.5 allocation calls per request, Ohkami 10.5 and Axum 29.5, excluding resizes.

The [request timeline and allocation report](bench/phases/README.md) separates worker time from client response handling. Akashi now keeps one custom header inline, saving one 192-byte allocation per successful typed POST. Across 12 pairs per connection count, paired p99 fell 7.8% at 128 connections and 2.5% at 256. At 256 connections p99.9 rose 5.6%. The earlier 64–256 connection sweep predates this storage change.

The [event batch experiments](bench/batches/README.md) compare 16, 64, 128 and 256 events per poll. Akashi keeps the 64-event default. In a direct follow-up, the 128-event candidate had a higher paired p99.9 at both 128 and 256 connections. The report includes scheduler traces, build instructions, and both sets of paired results.

The [string scan report](bench/strings/README.md) compares the new verified loop with poc.7. For the 1 KiB ASCII title, paired in-process CPU time fell 27.2% with full decoding and 24.9% with `json_field`. The typed HTTP workload used less server CPU in ten of twelve pairs, with mixed throughput and latency results.

The [JSON allocation report](bench/json-stack/README.md) compares the fixed stack with poc.6 and measures `json_field` separately. A nested echo request went from six heap allocations to one with single-field lookup. Median paired CPU time fell 28.9% for that input and rose 27.2% for a 1 KiB title with no siblings. The shared-host HTTP run with the fixed stack showed 2.1% lower throughput and 7.4% higher p99. The six-server comparison above still uses the full typed decoder.

The [epoll experiments](bench/epoll/README.md) compare four builds across two 12-round rotations. Akashi now shares a clock reading across each batch of active connections. Against Ohkami, the new build recorded lower p99 in five of ten pairs. The latest six-server run includes this runtime change.

The [streaming JSON report](bench/tail/README.md) compares `005af48` with poc.4. For in-process echo requests, median paired CPU time fell 20.6% for an escaped Unicode title and 23.5% for a 1 KiB ASCII title. HTTP throughput and p99 showed mixed results. Use `make tail` to trace slow requests and `make allocations` to check [heap requests](bench/tail/README.md#heap-allocations-per-echo-request).

Run `make profile` to sample CPU time, Linux runnable wait, and client latency for the JSON POST workload. Run `make fragments ARGS="--codec --rounds 10 --out /tmp/codec.json"` to compare in-process JSON echo requests against revision `5983836` without sockets. The [profiling guide](bench/profile.md) explains how to compare two builds and reproduce the measurements.

In the ten-round HTTP comparison with [5983836](https://github.com/relationalproof/akashi/commit/5983836), median CPU time fell from 5.46 to 4.92 µs per request. Throughput changed by less than 1%. Only four paired rounds had lower p99 latency.

### Fragmented requests

Run `make fragments` with the first preview commit available in your Git history. The [driver](bench/fragments.py) builds two temporary O3 binaries and alternates their order for six rounds on CPU 5. Use `ARGS="--cpu 2 --out /tmp/fragments.json"` to choose another CPU and output file.

The [in-process benchmark](bench/fragments.rt) feeds each decoder a growing POST request in fixed increments. It checks how many bytes the decoder consumes and compares every complete response byte for byte. Each timed batch lasts at least 50 ms. The table reports median time per request, including dispatch and response encoding. It excludes socket I/O.

| Header bytes | Body bytes | Bytes per read | First preview | [3a8ba4c](https://github.com/relationalproof/akashi/commit/3a8ba4cf858fbc4356fc42ab6decf019e415587d) |
|---:|---:|---:|---:|---:|
| 56 | 0 | One read | 0.34 µs | 0.23 µs |
| 7,956 | 0 | 8 | 2,671.54 µs | 25.24 µs |
| 7,960 | 65,536 | 128 | 10,916.71 µs | 25.31 µs |

The [raw trials](bench/fragments.json) show substantial variation on the shared host. The single-read ranges overlap. The fragmented cases isolate the cost of repeatedly scanning and parsing an unusually long header.

To compare against a later revision that already supports incremental scanning, use `make fragments ARGS="--baseline 8e9ca5e --out bench/headers.json"`. The [six-round comparison](bench/headers.json) covers the full change from `8e9ca5e` to `4ccdd6e`, including header parsing, request metadata, and route groups. It measures elapsed time, including handler dispatch. It does not count heap allocations.

| Input | 8e9ca5e | 4ccdd6e |
|---|---:|---:|
| Single read | 0.270 µs | 0.223 µs |
| Long header in 8-byte reads | 22.53 µs | 23.04 µs |
| Long header and 64 KiB body in 128-byte reads | 25.35 µs | 23.41 µs |

The timing ranges overlap in all three cases. These measurements do not establish a consistent speedup.

### Worker scaling

Run `make workers` to compare Akashi with 1, 2, and 4 workers. The [runner](bench/workers.py) rotates the order over three rounds. Each configuration serves the same mix of overlapping GET routes over 64 persistent loopback connections. The server can use CPUs 2–5 and the Go client uses CPUs 8–13. To change the CPU sets and save a separate run, use `make workers ARGS="--cpu 0-3 --clients-cpu 4-7 --out /tmp/workers.json"`.

The client checked the status and body of 3,852,223 measured requests across all nine trials. Each trial used a 750 ms warmup and a 1,250 ms measurement window. Values are medians of the per-round metrics.

| Workers | Req/s | Req/s range | p50 µs | p99 µs |
|---:|---:|---:|---:|---:|
| 1 | 182,510 | 173,762–193,651 | 305.1 | 1,293.4 |
| 2 | 302,118 | 263,145–321,307 | 156.8 | 1,591.9 |
| 4 | 538,337 | 517,682–589,266 | 72.2 | 1,241.2 |

On this shared host, four workers delivered 2.95 times the throughput of one worker. The [raw trials](bench/workers.json) show that p99 latency varied substantially and peaked at two workers by median. Linux assigns each connection to a listener, so the load per worker can vary. The GET comparison with Hono and Axum uses different CPU and connection counts.

## License

Akashi is licensed under the [Apache License, Version 2.0](LICENSE).
