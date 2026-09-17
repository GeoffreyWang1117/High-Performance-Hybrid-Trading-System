# Security

Titans is research software. It has never been connected to live markets or run
against capital, and nothing in it should be. That shapes what counts as a
security problem here.

## Attack surface, as it actually is

Checked against the code on 2026-09-16.

| Component | Network exposure |
|---|---|
| C++ tools under `build/` | **None inbound.** No binary binds, listens or accepts on a socket. Outbound only: HTTP to a model backend you point it at (`--host`/`--port`, default `localhost`), and a plain-TCP WebSocket client (`market_data/websocket_client.hpp`) that has no TLS and so cannot reach Binance's `wss://` stream at all. |
| `python/data/fetch_binance.py` | Outbound HTTPS to `data.binance.vision` only. Every archive is SHA256-checked against Binance's published checksum, and a mismatch aborts. |
| `python/serving/cpu_shim.py` | An HTTP server, bound to **`127.0.0.1` by default**. It has no authentication. Passing `--host 0.0.0.0` exposes an unauthenticated inference endpoint to your network. |
| `docker-compose.yml` → `titans-dashboard` | Streamlit bound to **`0.0.0.0:8501`** with no authentication. The dashboard displays synthetic data and says so, but it is reachable from the network when started this way. |
| `docker-compose.yml` → `ollama` | Publishes port `11434` with no authentication. |

There are no credentials, API keys or secrets anywhere in the repository, and no
code path reads one.

## What is in scope

- Anything that lets network input reach code execution, file writes outside
  the working tree, or unbounded resource use in the components above.
- A download path that accepts data without verifying its checksum.
- A default configuration that exposes a service beyond `localhost` without
  saying so. The two compose services above are known and listed here; a new
  one would be in scope.

## What is not a security issue here

- **Wrong numbers.** A result that does not match its artifact, a gate that
  passes when it should not, or a figure drawn from data nobody measured is the
  most serious class of defect in this repository, but it is a correctness
  defect. Open a normal issue with the *result discrepancy* template.
- The trading engine's risk manager not cancelling orders on a breach. There are
  no orders; `titans_engine` feeds itself a random walk.

## Reporting

**GitHub private vulnerability reporting is not enabled on this repository.**
Until it is, open a regular issue that says only that you need a private channel
to report a security problem, **without any details**, and the maintainer will
arrange one.

## Supported versions

Only `main`. There are no releases.
