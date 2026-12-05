# Hermes and Oustal

Each person of the household can have their own **Hermes** agent (Nous Research's self-hosted agent, decision 6). In
Oustal it shows up twice:

1. **"Mon Hermes" in the chat**: picked in the model selector of a conversation (or as the person's default model, or
   as the model of an AI task). Oustal talks to the agent through its OpenAI-compatible API.
2. **Hermes reads and changes its owner's Oustal data** (decision 20): Oustal is an **MCP server** (streamable HTTP)
   whose tools are the AI actions of the apps on that person's Apps page (tasks, notes, calendar…), run with **that
   person's rights only**.

Nothing here needs Hermes to be on the same machine; Oustal only needs to reach its API, and Hermes only needs to reach
Oustal's `/mcp`.

## 1. One Hermes per person

Hermes keeps everything (memory, sessions, skills, settings) in a *profile*: run one profile per person, each with its
own API server port and key.

```sh
hermes profile create lepikouze
cat >> ~/.hermes/profiles/lepikouze/.env <<'EOF'
API_SERVER_ENABLED=true
API_SERVER_HOST=0.0.0.0          # reachable from Oustal (default 127.0.0.1)
API_SERVER_PORT=8643
API_SERVER_KEY=<a long random key for this person>
OUSTAL_MCP_TOKEN=<the token this person creates in Oustal, step 3>
EOF
hermes -p lepikouze gateway      # logs "[API Server] API server listening on http://0.0.0.0:8643"
```

Do the same for the second person with another port (8644) and key. One container per person (the official Docker
image) works as well. `GET http://<host>:8643/v1/models` must answer with the key in `Authorization: Bearer …`.

Hermes's API exposes the agent's whole toolset (including its terminal): keep the port on the LAN, never on the
internet, and keep a strong key.

## 2. Tell Oustal where each Hermes is

Settings → **Hermes** (administrator): for each person, the address **with `/v1`** (`http://10.0.0.5:8643/v1`) and the
`API_SERVER_KEY` of their profile, then **Test** (Oustal reads `/v1/models`). The person then finds "Mon Hermes" in the
chat's model selector, in AI tasks, and can make it their default model in their account.

How Oustal talks to it:

- `POST <url>/chat/completions` with `stream: true` and `Authorization: Bearer <key>`; the whole conversation is sent
  each time (Hermes's Chat Completions endpoint is stateless) with a short system message from Oustal (date, language,
  name) that Hermes adds to its own;
- the `model` field is `hermes-agent` (Hermes ignores it and uses its own configured model);
- Hermes's `hermes.tool.progress` events are shown as tool activity in the conversation;
- Hermes runs elsewhere, so its requests are **not** in Oustal's inference queue (the queue protects the house's model
  servers: the providers marked "at home" in Settings → Models). If Hermes itself uses the same llama.cpp server, the
  two schedulers do not know each other.

## 3. Give Hermes access to Oustal (MCP)

In Oustal, the person opens **Account → Hermes access** and clicks **Create a token**: the token
(`oustal_mcp_…`) is shown **once**; the page also shows the server address (`https://<oustal>/mcp`). Tokens are
personal: each one reaches exactly what its owner may see and change, never another person's unshared data. The list
shows when each token was created and last used, and **Revoke** stops it at once.

In the person's Hermes profile, `~/.hermes/profiles/lepikouze/config.yaml`:

```yaml
mcp_servers:
  oustal:
    url: "https://home.example.org/mcp"          # Oustal's public address + /mcp (http://<lan-ip>:<port>/mcp works too)
    headers:
      Authorization: "Bearer ${OUSTAL_MCP_TOKEN}"   # read from the profile's .env; refused if the variable is missing
    timeout: 120
    connect_timeout: 30
```

Then `/reload-mcp` in Hermes (or restart its gateway). Hermes lists the tools: `tasks__add_tasks`, `tasks__find_tasks`,
`notes__create_note`, `calendar__list_events`, … — one per AI action of the person's apps, with their JSON schema,
a title, and the MCP hints `readOnlyHint` / `destructiveHint` (deleting is marked destructive, so Hermes's own approval
rules can ask first). A tool of an app the person removed from their Apps page disappears from the list.

### The MCP server in short

- Transport: streamable HTTP, **stateless**: each `POST /mcp` carries one JSON-RPC message (or a batch) and gets a JSON
  answer; notifications get `202`. `GET /mcp` answers `405` (no server-to-client stream, allowed by the protocol), so
  no SSE fallback is needed.
- Protocol versions: 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05 (the client's is echoed when known).
- Methods: `initialize`, `ping`, `tools/list`, `tools/call`. A failing call answers `isError: true` with a short reason
  ("no such task or list"); an unknown tool is a JSON-RPC error `-32602`.
- Authentication: `Authorization: Bearer oustal_mcp_…`, else `401`. Tokens are stored hashed; a revoked token or a
  deactivated account is refused.
- Tested with the official MCP Python client (`tests/test_lot5_mcp_hermes.py`).

Quick check from a shell:

```sh
curl -s https://home.example.org/mcp -H "Authorization: Bearer $OUSTAL_MCP_TOKEN" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | head -c 400
```

## What Oustal does not do (yet)

- Hermes is not deployed with Oustal; its setup is the household's (sources: the `user-guide/features/api-server.md`,
  `user-guide/features/mcp.md` and `user-guide/profiles.md` pages of Hermes's documentation).
- Oustal's own assistant has no web search (decision 21); Hermes may have its own.
