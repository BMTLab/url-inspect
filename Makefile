SHELL := bash
.SHELLFLAGS := -o errexit -o nounset -o pipefail -c
.DEFAULT_GOAL := help

PYTHON ?= python3

.PHONY: help check test

help: ## List the targets
	@grep -hE '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{ printf "%-6s %s\n", $$1, $$2 }'

check: test ## Run everything a change must pass

test: ## Run the tests of tests/
	$(PYTHON) -B -m unittest discover --start-directory tests --top-level-directory .
