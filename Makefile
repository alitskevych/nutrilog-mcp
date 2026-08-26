# Two separate start commands, on purpose — see README.
#
# `make` with no target prints the list rather than starting a server. The first target used
# to be `server`, so a bare `make` bound port 8931 — a surprise for anyone who types `make`
# to see what a repository offers, and one that then makes `make server` fail as a port clash.
#
# Flags cannot be appended to these targets: `make agent DAY=x --dry-run` hands `--dry-run`
# to make, not to the agent, and make quietly does nothing. That is why the variants exist as
# their own targets, and why anything rarer goes through `uv run python -m agent …` directly.
.DEFAULT_GOAL := help
.PHONY: help server agent agent-dry agent-verbose doctor list-tools read-day capture-obsidian gen-docs reset-state demo demo-dry secret-sweep test data data-refetch whoop-verify verify

help:                         ## this list
	@grep -hE '^[a-z-]+:.*?##' $(MAKEFILE_LIST) \
	  | sed -e 's/:.*##/·/' \
	  | awk -F'·' '{printf "  \033[1m%-16s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "  Two terminals: 'make server' in one, everything else in the other."
	@echo "  DAY is one of 2026-08-22 (clean), 2026-08-23 (dirty), 2026-08-24 (over budget)."
	@echo "  Setup, in order, is in README.md; the demo script is in DEFENCE.md."

server:                       ## terminal 1: the custom MCP server, listening before the agent exists
	uv run python -m server

list-tools:                   ## introspect the tool set without binding a port
	uv run python -m server --list-tools

agent:                        ## terminal 2: one agent run (DAY=YYYY-MM-DD)
	uv run python -m agent --date $(DAY)

agent-dry:                    ## the same, printing the verdict diff instead of writing it
	uv run python -m agent --date $(DAY) --dry-run

agent-verbose:                ## the same, plus the raw tool output for every stage
	uv run python -m agent --date $(DAY) --verbose

doctor:                       ## both MCP connections, the model path and the install, one screenful
	uv run python -m agent --doctor

read-day:                     ## stage one only: gather the day's inputs from the vault (DAY=YYYY-MM-DD)
	uv run python -m agent --date $(DAY) --read-day

capture-obsidian:             ## re-capture the Obsidian contract artifacts from the live connection
	uv run python -m agent.capture_contract

gen-docs:                     ## regenerate docs/tools.md from the running custom server
	uv run python -m agent.gen_tools_doc

test:                         ## the whole suite; needs no server, no vault and no keys
	uv run pytest -q

verify:                       ## run every documented claim as a command; rewrites docs/EVIDENCE.md
	uv run python -m agent.verify

data:                         ## rebuild every derived dataset from its primary source
	uv run --group scrape python data/scrape_nasem_appj.py
	uv run --group scrape python data/usda_sr_legacy/build_subset.py
	uv run python data/build_portion_table.py
	uv run python data/validate_catalog.py
	uv run python data/whoop/generate_synthetic.py
	uv run python data/validate_supplement_stack.py

data-refetch:                 ## same, but re-download from NCBI and USDA first
	uv run --group scrape python data/scrape_nasem_appj.py --refetch
	uv run --group scrape python data/usda_sr_legacy/build_subset.py --refetch
	uv run python data/build_portion_table.py
	uv run python data/validate_catalog.py
	uv run python data/whoop/generate_synthetic.py
	uv run python data/validate_supplement_stack.py

whoop-verify:                 ## diff a fresh real export against the committed schema manifest
	uv run python data/whoop/capture_schema.py --verify --from $(EXPORT)

reset-state:                  ## restore the vault from pristine and clear the ledger
	uv run python -m agent.reset_state

demo:                         ## scripted end-to-end pass: reset, doctor, four tools, verdict, failure
	uv run python -m agent.demo

demo-dry:                     ## the same, but print the verdict diff instead of writing it
	uv run python -m agent.demo --dry-run

secret-sweep:                 ## ignore rules, tracked files and git history, checked for credentials
	uv run pytest tests/test_no_secrets.py -q

# There is no `record-fixtures` target: the Open Food Facts client it would record for is not
# implemented (T29). `off_live` stays a declared source that degrades with SOURCE_UNAVAILABLE.
