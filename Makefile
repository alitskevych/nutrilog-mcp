# Two separate start commands, on purpose — see README.
.PHONY: server agent doctor list-tools reset-state demo gen-docs record-fixtures test

server:                       ## terminal 1: the custom MCP server, listening before the agent exists
	uv run python -m server

list-tools:                   ## introspect the tool set without binding a port
	uv run python -m server --list-tools

agent:                        ## terminal 2: one agent run (DAY=YYYY-MM-DD)
	uv run python -m agent --date $(DAY)

doctor:                       ## both MCP connections + inference provider, one screenful
	uv run python -m agent --doctor

test:
	uv run pytest -q

# reset-state / demo / gen-docs / record-fixtures land with T32, T14 and T29.
