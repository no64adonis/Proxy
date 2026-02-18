# OpenAI-Compatible Proxy Server

A lightweight, locally-hosted HTTP server that acts as an **OpenAI-compatible reverse proxy**. It accepts OpenAI-style requests from clients and forwards them to an upstream OpenAI-compatible provider (e.g., Chutes, OpenAI, Azure, etc.).

## Features

- **OpenAI-compatible endpoints**: `/v1/chat/completions`, `/v1/embeddings`, `/v1/models`
- **Streaming support**: Full SSE streaming pass-through without buffering
- **Authentication**: Local API key protection to prevent open relay
- **Real upstream models**: `/v1/models` returns the actual upstream model list (no fake models)
- **Optional models caching**: Reduce latency and upstream calls with in-memory cache
- **CORS support**: Configurable for web clients
- **Clean logging**: Request IDs, latency tracking, no secret logging
- **Error handling**: OpenAI-style error responses, proper HTTP status codes

## Quick Start

### 1. Install Dependencies

```powershell
pip install -r requirements.txt
```

### 2. Set Environment Variables

In PowerShell:

```powershell
# Required
$env:UPSTREAM_BASE="https://llm.chutes.ai/v1"  # Your provider's base URL
$env:UPSTREAM_API_KEY="your-upstream-api-key"  # From your provider
$env:PROXY_API_KEY="your-local-proxy-key"      # Choose a secure key for clients

# Optional - see Configuration section below
$env:PORT="4000"
```

To make these permanent (persist across sessions), use:

```powershell
# Set user-level environment variables permanently
[Environment]::SetEnvironmentVariable("UPSTREAM_BASE", "https://llm.chutes.ai/v1", "User")
[Environment]::SetEnvironmentVariable("UPSTREAM_API_KEY", "your-upstream-api-key", "User")
[Environment]::SetEnvironmentVariable("PROXY_API_KEY", "your-local-proxy-key", "User")
```

Then restart your PowerShell session.

### 3. Run the Server

```powershell
# Option 1: Using uvicorn directly
uvicorn app:app --host 0.0.0.0 --port 4000

# Option 2: Using Python
python app.py
```

The server will start at `http://localhost:4000`.

## Configuration

### Required Environment Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `UPSTREAM_BASE` | Base URL of the upstream provider | `https://llm.chutes.ai/v1` |
| `UPSTREAM_API_KEY` | API key for the upstream provider | `sk-...` |
| `PROXY_API_KEY` | API key clients must use to access this proxy | `sk-local-...` |

### Optional Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `4000` | Server port |
| `DEFAULT_MODEL` | (none) | Fallback model if request doesn't specify one |
| `MODEL_MAP` | `{}` | JSON mapping of client→upstream model names for chat/completions |
| `DISABLE_MODELS_ENDPOINT` | `0` | Set to `1` to disable `/v1/models` endpoint (returns 404) |
| `MODELS_CACHE_SECONDS` | `0` | Cache duration for `/v1/models` response (0 = disabled) |
| `DROP_UNSUPPORTED_PARAMS` | `1` | Remove params some providers don't support |
| `CORS_ALLOW_ORIGINS` | `*` | Comma-separated allowed origins |
| `LOG_LEVEL` | `info` | Logging level: debug, info, warning, error |
| `LOG_BODY` | `0` | Set to `1` to log request bodies (for debugging) |
| `REQUEST_TIMEOUT_CONNECT` | `10` | Connection timeout in seconds |
| `REQUEST_TIMEOUT_WRITE` | `30` | Write timeout in seconds |
| `REQUEST_TIMEOUT_READ` | (none) | Read timeout (none = infinite, good for streaming) |

### Example: Chutes Configuration

```powershell
$env:UPSTREAM_BASE="https://llm.chutes.ai/v1"
$env:UPSTREAM_API_KEY="your-chutes-api-key"
$env:PROXY_API_KEY="your-secure-local-key"
```

## API Usage

### Health Check

```powershell
curl http://localhost:4000/health
```

### List Models (Passthrough to Upstream)

The `/v1/models` endpoint returns the **real upstream model list** - no fake models, no `owned_by: "proxy"` entries. It's a strict passthrough to the upstream provider.

```powershell
curl http://localhost:4000/v1/models -H "Authorization: Bearer $env:PROXY_API_KEY"
```

This will return exactly what the upstream provider returns, byte-for-byte.

### Disable Models Endpoint

If you don't want to expose the models endpoint:

```powershell
$env:DISABLE_MODELS_ENDPOINT="1"
```

When disabled, requests to `/v1/models` will return 404:

```json
{"error":{"message":"models endpoint disabled","type":"proxy_error"}}
```

### Cache Models Response

To reduce latency and upstream calls, enable caching:

```powershell
$env:MODELS_CACHE_SECONDS="300"  # Cache for 5 minutes
```

The cache:
- Stores the exact upstream response bytes, content-type, and status code
- Only caches successful responses (status < 400)
- Is in-memory only (cleared on restart)

### Chat Completions (Non-streaming)

```powershell
curl http://localhost:4000/v1/chat/completions `
  -H "Authorization: Bearer $env:PROXY_API_KEY" `
  -H "Content-Type: application/json" `
  -d '{"model":"upstream-model-id","messages":[{"role":"user","content":"Say hi"}]}'
```

**Note**: Use the real model ID from the upstream provider. The proxy does not rewrite model names unless you configure `MODEL_MAP`.

### Chat Completions (Streaming)

```powershell
curl -N http://localhost:4000/v1/chat/completions `
  -H "Authorization: Bearer $env:PROXY_API_KEY" `
  -H "Content-Type: application/json" `
  -d '{"model":"upstream-model-id","stream":true,"messages":[{"role":"user","content":"Write 3 short lines."}]}'
```

### Embeddings

```powershell
curl http://localhost:4000/v1/embeddings `
  -H "Authorization: Bearer $env:PROXY_API_KEY" `
  -H "Content-Type: application/json" `
  -d '{"model":"text-embedding-3-small","input":"Hello world"}'
```

## Advanced Configuration

### Model Mapping (Chat/Completions Only)

Map client-friendly names to upstream model names for chat completions:

```powershell
# Use single quotes for JSON to avoid PowerShell variable expansion
$env:MODEL_MAP='{"gpt-4":"chutesai/Llama-4-Maverick-17B-128E-Instruct-FP8","claude":"anthropic/claude-3-opus"}'
```

Now clients can request `"model": "gpt-4"` and it will be rewritten to the upstream model.

**Note**: Model mapping only applies to `/v1/chat/completions`, NOT to `/v1/models`. The models endpoint always returns the real upstream list.

### Default Model

If clients don't specify a model, you can set a default:

```powershell
$env:DEFAULT_MODEL="chutesai/Llama-4-Maverick-17B-128E-Instruct-FP8"
```

If no model is provided and `DEFAULT_MODEL` is not set, the proxy returns:

```json
{"error":{"message":"Missing required field: model","type":"invalid_request_error"}}
```

### Dropping Unsupported Parameters

Some providers don't support all OpenAI parameters. Enable this to automatically remove known problematic ones:

```powershell
$env:DROP_UNSUPPORTED_PARAMS="1"
$env:UNSUPPORTED_PARAMS="user,seed,response_format,service_tier"
```

## Testing

### Test Models Endpoint

```bash
# Should return the exact upstream response
curl http://localhost:4000/v1/models -H "Authorization: Bearer $PROXY_API_KEY"
```

### Test Chat Completions with Real Model

```bash
# First, get the model ID from upstream
curl http://localhost:4000/v1/models -H "Authorization: Bearer $PROXY_API_KEY"

# Then use that model ID
curl http://localhost:4000/v1/chat/completions \
  -H "Authorization: Bearer $PROXY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"actual-upstream-model-id","messages":[{"role":"user","content":"Hello"}]}'
```

### Test Models Endpoint Disabled

```bash
export DISABLE_MODELS_ENDPOINT=1
curl http://localhost:4000/v1/models -H "Authorization: Bearer $PROXY_API_KEY"
# Should return 404
```

## Troubleshooting

### CORS Errors in Browser

If you see CORS errors in the browser:

1. Check that `CORS_ALLOW_ORIGINS` includes your frontend URL (or use `*` for development)
2. Ensure the browser request includes the `Authorization` header in the allowed headers

### Mixed Content Errors

If your frontend is served over HTTPS but the proxy is HTTP:

1. **Development**: Use a local HTTPS proxy or serve frontend over HTTP
2. **Production**: Deploy the proxy behind an HTTPS reverse proxy (nginx, Caddy, etc.)

### Upstream Timeouts

For long-running or streaming requests:

```powershell
# Set to empty string for infinite timeout (good for streaming)
$env:REQUEST_TIMEOUT_READ=""
```

### Debugging

Enable debug logging and body logging:

```powershell
$env:LOG_LEVEL="debug"
$env:LOG_BODY="1"
```

### Models Endpoint Returns Upstream Errors

If `/v1/models` returns 401, 403, or other errors - that's expected! The proxy passes through upstream errors exactly as-is. Check your `UPSTREAM_API_KEY` is valid.

## Security Warning

⚠️ **Do not expose this proxy publicly without additional security.**

This proxy is designed for **local development and trusted networks**. If you need to expose it:

1. Use HTTPS (via reverse proxy)
2. Restrict `CORS_ALLOW_ORIGINS` to specific domains
3. Use strong, randomly generated `PROXY_API_KEY`
4. Consider adding rate limiting and IP restrictions
5. Never commit secrets to version control

## Project Structure

```
.
├── app.py              # FastAPI application
├── config.py           # Configuration loading
├── proxy.py            # Upstream forwarding logic
├── requirements.txt    # Python dependencies
└── README.md           # This file
```

## License

MIT License - Use at your own risk.
