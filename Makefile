# Two separate start commands, on purpose — see README.
.PHONY: server agent agent-dry agent-verbose doctor list-tools read-day capture-obsidian gen-docs reset-state demo demo-dry secret-sweep record-fixtures test data data-refetch whoop-verify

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

doctor:                       ## both MCP connections + inference provider, one screenful
	uv run python -m agent --doctor

read-day:                     ## stage one: gather the day's inputs from the vault (DAY=YYYY-MM-DD)
	uv run python -m agent --date $(DAY)

capture-obsidian:             ## re-capture the Obsidian contract artifacts from the live connection
	uv run python -m agent.capture_contract

gen-docs:                     ## regenerate docs/tools.md from the running custom server
	uv run python -m agent.gen_tools_doc

test:
	uv run pytest -q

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

# record-fixtures lands with T29.
