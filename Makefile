BAZEL ?= $(or $(wildcard ../rattle/rattle/build/bazel),bazel)
GO ?= $(or $(wildcard $(HOME)/.local/share/mise/installs/go/latest/bin/go),go)
CARGO ?= $(or $(wildcard $(HOME)/.cargo/bin/cargo),cargo)
export BAZEL GO CARGO

.PHONY: build run hello test mutations check bench

build:
	$(BAZEL) build //cli:akashi_cli

run: build
	bazel-bin/cli/akashi_cli

hello:
	$(BAZEL) build //examples/hello

test:
	$(BAZEL) test //:akashi_test --test_output=errors

mutations:
	python3 tests/mutations.py

node_modules/.package-lock.json: package-lock.json package.json
	npm ci --ignore-scripts --no-audit --no-fund

check: rust-bench rust-client build hello test node_modules/.package-lock.json
	$(CARGO) test --release --locked --manifest-path bench/client/Cargo.toml
	$(GO) test bench/load.go bench/load_test.go
	python3 bench/run.py --check
	python3 -B bench/posts.py --check
	python3 -B tests/load_clients.py
	python3 -B tests/benchmarks.py
	python3 tests/runtime.py
	python3 -B tests/worker_balance.py Ownership.test_replacement_and_progress

bench: axum build node_modules/.package-lock.json
	python3 bench/run.py $(ARGS)

.PHONY: scale
scale: build
	python3 bench/scale.py $(ARGS)

.PHONY: axum rust-bench
axum: rust-bench

rust-bench:
	$(CARGO) build --release --locked --manifest-path bench/rust/Cargo.toml

.PHONY: verify
verify: check mutations
	@for n in 10 100 1000 10000; do bazel-bin/cli/akashi_cli scale $$n >/dev/null || exit 1; done

.PHONY: fragments
fragments:
	python3 bench/fragments.py $(ARGS)

.PHONY: workers
workers: build
	python3 -B bench/workers.py $(ARGS)

.PHONY: posts
posts: rust-bench build node_modules/.package-lock.json
	python3 -B bench/posts.py $(ARGS)

.PHONY: profile
profile: build
	python3 -B bench/profile.py $(ARGS)

.PHONY: tail
tail: build
	python3 -B bench/tail.py $(ARGS)

.PHONY: allocations
allocations:
	python3 -B bench/allocations.py $(ARGS)

.PHONY: batches
batches: build
	python3 -B bench/batches.py $(ARGS)

.PHONY: phases
phases:
	python3 -B bench/phases.py $(ARGS)

.PHONY: timeline
timeline: rust-client node_modules/.package-lock.json
	python3 -B bench/timeline.py $(ARGS)

.PHONY: rust-client
rust-client:
	$(CARGO) build --release --locked --manifest-path bench/client/Cargo.toml

.PHONY: cross
cross: rust-bench rust-client build node_modules/.package-lock.json
	python3 -B bench/cross.py $(ARGS)

.PHONY: costs
costs: rust-bench rust-client build node_modules/.package-lock.json
	python3 -B bench/costs.py $(ARGS)

.PHONY: socket-events
socket-events: rust-bench build
	python3 -B bench/socket_events.py $(ARGS)

.PHONY: rason
rason:
	python3 -B bench/rason.py $(ARGS)

.PHONY: rason-server rason-check
rason-server:
	$(BAZEL) build //examples/rason:rason_server

rason-check: build rason-server
	$(BAZEL) test //adapters/rason:akashi_rason_test --test_output=errors
	python3 -B tests/rason_server.py
	python3 -B bench/depth.py bazel-bin/examples/rason/rason_server

.PHONY: placement
placement: rason-server rust-client
	python3 -B bench/placement.py $(ARGS)

.PHONY: worker-costs
worker-costs: rason-server rust-client
	python3 -B bench/worker_costs.py $(ARGS)

.PHONY: paced
paced: rust-bench rust-client rason-server node_modules/.package-lock.json
	python3 -B bench/paced.py $(ARGS)

.PHONY: paced-workers
paced-workers: rust-client rason-server
	python3 -B bench/paced_workers.py $(ARGS)

.PHONY: balance
balance: rust-client rason-server
	python3 -B bench/balance.py $(ARGS)

.PHONY: transport
transport: rason-server
	python3 -B bench/transport.py $(ARGS)

.PHONY: connect-costs
connect-costs: rason-server
	python3 -B bench/connect.py $(ARGS)

.PHONY: pipeline
pipeline: rust-bench rust-client rason-server node_modules/.package-lock.json
	python3 -B bench/pipeline.py $(ARGS)

.PHONY: read-budget
read-budget: rust-client node_modules/.package-lock.json
	python3 -B bench/read_budget.py $(ARGS)

.PHONY: read-cycles
read-cycles: rust-client node_modules/.package-lock.json
	python3 -B bench/read_cycles.py $(ARGS)

.PHONY: fairness
fairness: rust-client node_modules/.package-lock.json
	python3 -B bench/fairness.py $(ARGS)

.PHONY: saturation
saturation: rust-bench rust-client rason-server node_modules/.package-lock.json
	python3 -B bench/saturation.py $(ARGS)

.PHONY: windows
windows: rust-client rason-server
	python3 -B bench/windows.py $(ARGS)

.PHONY: window-cross
window-cross: rust-bench rust-client rason-server node_modules/.package-lock.json
	python3 -B bench/window_cross.py $(ARGS)

.PHONY: sustained
sustained: rust-bench rust-client rason-server node_modules/.package-lock.json
	python3 -B bench/sustained.py $(ARGS)

.PHONY: socket-batch
socket-batch: rust-client rason-server
	@test -n "$(OUT)" || { echo 'Set OUT to a new results directory'; exit 1; }
	python3 -B bench/socket_batch_build.py --bin "$(OUT)/bin"
	python3 -B bench/socket_batch.py --bin "$(OUT)/bin" --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/socket_batch_probe.py "$(OUT)/trials.json" --bin "$(OUT)/bin" --out "$(OUT)/probes.json"
	python3 -B bench/socket_batch_control.py "$(OUT)/trials.json" --bin "$(OUT)/bin" --out "$(OUT)/control.json"
	python3 -B bench/socket_batch_report.py "$(OUT)" --chart "$(OUT)/scheduling.svg"

.PHONY: mixed
mixed: rust-client rason-server
	@test -n "$(OUT)" || { echo 'Set OUT to a new results directory'; exit 1; }
	python3 -B bench/socket_batch_build.py --bin "$(OUT)/bin"
	python3 -B bench/mixed.py --bin "$(OUT)/bin" --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/mixed_probe.py "$(OUT)/trials.json" --bin "$(OUT)/bin" --out "$(OUT)/probes.json"
	python3 -B bench/mixed_report.py "$(OUT)/trials.json" --chart "$(OUT)/comparison.svg"

.PHONY: turns
turns: rust-client rason-server
	@test -n "$(OUT)" || { echo 'Set OUT to a new results directory'; exit 1; }
	python3 -B bench/turn_build.py --bin "$(OUT)/bin"
	python3 -B bench/turn_trace_build.py --bin "$(OUT)/trace"
	python3 -B bench/turns.py --bin "$(OUT)/bin" --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/turn_trace.py "$(OUT)/trials.json" --bin "$(OUT)/trace" --out "$(OUT)/observations.json"
	python3 -B bench/turn_report.py "$(OUT)" --chart "$(OUT)/comparison.svg"

.PHONY: turn-wait
turn-wait: rust-client rason-server
	@test -n "$(OUT)" || { echo 'Set OUT to a new results directory'; exit 1; }
	python3 -B bench/turn_build.py --bin "$(OUT)/bin"
	python3 -B bench/turn_trace_build.py --timeline --bin "$(OUT)/trace"
	python3 -B bench/turn_wait.py --bin "$(OUT)/bin" --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/turn_wait.py --bin "$(OUT)/bin" --out "$(OUT)/pressure.json" --pressure $(ARGS)
	python3 -B bench/turn_wait_trace.py "$(OUT)/trials.json" --bin "$(OUT)/trace" --out "$(OUT)/observations.json"
	python3 -B bench/turn_wait_report.py "$(OUT)" --chart "$(OUT)/phases.svg"

.PHONY: receive
receive: rust-client rason-server
	@test -n "$(OUT)" || { echo 'Set OUT to a new results directory'; exit 1; }
	python3 -B bench/turn_trace_build.py --receive --bin "$(OUT)/trace"
	python3 -B bench/receive_capture.py --bin "$(OUT)/trace" --out "$(OUT)/raw" $(ARGS)
	python3 -B bench/receive_join.py "$(OUT)/raw" --out "$(OUT)/observations.json"
	python3 -B bench/receive_report.py "$(OUT)/observations.json" --chart "$(OUT)/pairs.svg"

.PHONY: drivers
drivers: rust-client rust-bench rason-server node_modules/.package-lock.json
	@test -n "$(OUT)" || { echo 'Set OUT to a results directory'; exit 1; }
	mkdir -p "$(OUT)"
	python3 -B bench/drivers.py --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/driver_nodelay.py "$(OUT)/trials.json" --out "$(OUT)/nodelay.json"
	python3 -B bench/driver_report.py "$(OUT)/trials.json" --nodelay "$(OUT)/nodelay.json" --chart "$(OUT)/comparison.svg"

.PHONY: duel
duel: rust-client rust-bench rason-server node_modules/.package-lock.json
	@test -n "$(OUT)" || { echo 'Set OUT to a results directory'; exit 1; }
	mkdir -p "$(OUT)"
	python3 -B bench/duel.py --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/duel_build.py --bin "$(OUT)/bin"
	python3 -B bench/duel_trace.py "$(OUT)/trials.json" --bin "$(OUT)/bin" --raw "$(OUT)/raw" --out "$(OUT)/probes.json"
	python3 -B bench/duel_paced.py "$(OUT)/trials.json" --out "$(OUT)/paced.json"
	python3 -B bench/duel_report.py "$(OUT)" --chart "$(OUT)/pairs.svg"

.PHONY: affinity
affinity: rust-client rust-bench rason-server node_modules/.package-lock.json
	@test -n "$(OUT)" || { echo 'Set OUT to a results directory'; exit 1; }
	mkdir -p "$(OUT)"
	python3 -B bench/affinity.py --out "$(OUT)/trials.json" $(ARGS)
	python3 -B bench/duel_build.py --bin "$(OUT)/bin"
	python3 -B bench/affinity_trace.py "$(OUT)/trials.json" --bin "$(OUT)/bin" --raw "$(OUT)/raw" --out "$(OUT)/probes.json"
	python3 -B bench/affinity_report.py "$(OUT)" --chart "$(OUT)/controls.svg"
