BAZEL ?= $(or $(wildcard ../rattle/rattle/build/bazel),bazel)
GO ?= $(or $(wildcard $(HOME)/.local/share/mise/installs/go/latest/bin/go),go)
export BAZEL GO

.PHONY: build run test mutations check bench

build:
	$(BAZEL) build //:akashi

run: build
	bazel-bin/akashi

test:
	$(BAZEL) test //:akashi_test --test_output=errors

mutations:
	python3 tests/mutations.py

node_modules/.package-lock.json: package-lock.json package.json
	npm ci --ignore-scripts --no-audit --no-fund

check: build test node_modules/.package-lock.json
	python3 bench/run.py --check
	python3 tests/runtime.py

bench: build node_modules/.package-lock.json
	python3 bench/run.py $(ARGS)

.PHONY: scale
scale: build
	python3 bench/scale.py $(ARGS)
