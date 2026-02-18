"""FastAPI application for OpenAI-compatible proxy server."""

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from config import Config, load_config
from proxy import ProxyClient

# Global state
config: Config
proxy_client: ProxyClient


def setup_logging(log_level: str) -> None:
    """Configure logging with the specified level."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    # Reduce noise from httpx
    logging.getLogger("httpx").setLevel(logging.WARNING)


def verify_auth(authorization: Optional[str] = Header(None)) -> None:
    """Verify the proxy API key from Authorization header."""
    global config

    if not authorization:
        raise HTTPException(
            status_code=401,
            detail={
                "error": {
                    "message": "Missing Authorization header",
                    "type": "authentication_error",
                }
            },
        )

    auth_parts = authorization.split()
    if len(auth_parts) != 2 or auth_parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail={
                "error": {
                    "message": "Invalid Authorization format. Use: Bearer <token>",
                    "type": "authentication_error",
                }
            },
        )

    token = auth_parts[1]
    if token != config.proxy_api_key:
        raise HTTPException(
            status_code=401,
            detail={
                "error": {"message": "Unauthorized", "type": "authentication_error"}
            },
        )


# Load config at module level so CORS can be set up before app starts
try:
    _startup_config = load_config()
    _cors_origins = _startup_config.cors_allow_origins
except Exception:
    # Use default if config fails (will fail later if running)
    _cors_origins = ["*"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan."""
    global config, proxy_client

    # Startup
    config = load_config()
    setup_logging(config.log_level)
    proxy_client = ProxyClient(config)

    logger = logging.getLogger(__name__)
    logger.info(f"Starting proxy server on {config.host}:{config.port}")
    logger.info(f"Upstream base: {config.upstream_base}")

    if config.disable_models_endpoint:
        logger.info("/v1/models endpoint is DISABLED")
    elif config.models_cache_seconds > 0:
        logger.info(f"/v1/models cache enabled: {config.models_cache_seconds}s")

    yield

    # Shutdown
    await proxy_client.close()
    logger.info("Proxy server shut down")


# Create FastAPI app with CORS middleware
app = FastAPI(
    title="OpenAI Proxy",
    description="OpenAI-compatible reverse proxy for LLM providers",
    version="1.0.0",
    lifespan=lifespan,
)

# Add CORS middleware at app creation time
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Request ID middleware
@app.middleware("http")
async def add_request_id(request: Request, call_next):
    """Add request ID and log requests."""
    request_id = str(uuid.uuid4())[:8]
    request.state.request_id = request_id

    logger = logging.getLogger(__name__)

    start_time = time.time()
    response = await call_next(request)
    duration = (time.time() - start_time) * 1000

    logger.info(
        f"[{request_id}] {request.method} {request.url.path} - "
        f"Status: {response.status_code} - Duration: {duration:.2f}ms"
    )

    return response


@app.get("/health")
async def health_check() -> Dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}


# Dynamic route registration for /v1/models
def register_models_route():
    """Register /v1/models route if not disabled."""

    @app.get("/v1/models")
    async def list_models(
        _auth: None = Depends(verify_auth),
        openai_organization: Optional[str] = Header(None, alias="OpenAI-Organization"),
    ):
        """
        List available models - strict passthrough to upstream.

        Returns the exact upstream response with no filtering or transformation.
        """
        global proxy_client

        # Build optional headers to forward
        client_headers = {}
        if openai_organization:
            client_headers["OpenAI-Organization"] = openai_organization

        return await proxy_client.get_models_passthrough(client_headers)


# Register /v1/models route unless disabled
try:
    _startup_config = load_config()
    if not _startup_config.disable_models_endpoint:
        register_models_route()
except Exception:
    # If config fails, register the route anyway (will fail later if running)
    register_models_route()


@app.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    _auth: None = Depends(verify_auth),
) -> Any:
    """Handle chat completion requests (streaming and non-streaming)."""
    global proxy_client, config

    logger = logging.getLogger(__name__)
    request_id = getattr(request.state, "request_id", "unknown")

    # Parse request body
    try:
        body = await request.json()
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "message": f"Invalid JSON: {str(e)}",
                    "type": "invalid_request_error",
                }
            },
        )

    # Check for model field - required unless DEFAULT_MODEL is set
    model = body.get("model")
    if not model:
        if config.default_model:
            body["model"] = config.default_model
            logger.debug(f"[{request_id}] Using default model: {config.default_model}")
        else:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": {
                        "message": "Missing required field: model",
                        "type": "invalid_request_error",
                    }
                },
            )

    # Check for stream flag
    is_stream = body.get("stream", False)

    logger.info(
        f"[{request_id}] Chat completion - model: {body.get('model')}, stream: {is_stream}"
    )

    try:
        result = await proxy_client.forward_request(
            endpoint="/chat/completions",
            request_body=body,
            stream=is_stream,
        )

        if isinstance(result, StreamingResponse):
            return result
        else:
            return JSONResponse(content=result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[{request_id}] Error processing request")
        raise HTTPException(
            status_code=500,
            detail={"error": {"message": str(e), "type": "proxy_error"}},
        )


@app.post("/v1/embeddings")
async def create_embeddings(
    request: Request,
    _auth: None = Depends(verify_auth),
) -> Any:
    """Handle embedding requests."""
    global proxy_client

    logger = logging.getLogger(__name__)
    request_id = getattr(request.state, "request_id", "unknown")

    # Parse request body
    try:
        body = await request.json()
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "message": f"Invalid JSON: {str(e)}",
                    "type": "invalid_request_error",
                }
            },
        )

    model = body.get("model", "unknown")
    logger.info(f"[{request_id}] Embeddings - model: {model}")

    try:
        result = await proxy_client.forward_request(
            endpoint="/embeddings",
            request_body=body,
            stream=False,
        )
        return JSONResponse(content=result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[{request_id}] Error processing embeddings")
        raise HTTPException(
            status_code=500,
            detail={"error": {"message": str(e), "type": "proxy_error"}},
        )


# Error handlers
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """Format HTTP exceptions as OpenAI-style errors."""
    if isinstance(exc.detail, dict):
        content = exc.detail
    else:
        content = {"error": {"message": str(exc.detail), "type": "proxy_error"}}

    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    """Handle unexpected exceptions."""
    logger = logging.getLogger(__name__)
    logger.exception("Unhandled exception")

    return JSONResponse(
        status_code=500,
        content={
            "error": {"message": "Internal server error", "type": "internal_error"}
        },
    )


if __name__ == "__main__":
    import uvicorn

    # Load config for running directly
    config = load_config()
    setup_logging(config.log_level)

    uvicorn.run(
        "app:app",
        host=config.host,
        port=config.port,
        log_level=config.log_level,
    )
