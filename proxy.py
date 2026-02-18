"""Proxy forwarding logic for upstream OpenAI-compatible API."""

import json
import logging
import time
from typing import Any, AsyncIterator, Dict, Optional, Tuple

import httpx
from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse

from config import Config

logger = logging.getLogger(__name__)


class ModelsCache:
    """In-memory cache for /v1/models response."""

    def __init__(self, ttl_seconds: int):
        self.ttl_seconds = ttl_seconds
        self._cached_data: Optional[bytes] = None
        self._cached_content_type: Optional[str] = None
        self._cached_status: Optional[int] = None
        self._cached_at: float = 0

    def get(self) -> Optional[Tuple[bytes, str, int]]:
        """Get cached response if valid, else None."""
        if self._cached_data is None:
            return None
        if time.time() - self._cached_at > self.ttl_seconds:
            # Cache expired
            self._cached_data = None
            return None
        return (self._cached_data, self._cached_content_type, self._cached_status)

    def set(self, data: bytes, content_type: str, status: int) -> None:
        """Cache the response."""
        self._cached_data = data
        self._cached_content_type = content_type
        self._cached_status = status
        self._cached_at = time.time()

    def clear(self) -> None:
        """Clear the cache."""
        self._cached_data = None
        self._cached_content_type = None
        self._cached_status = None
        self._cached_at = 0


class ProxyClient:
    """Client for forwarding requests to upstream provider."""

    def __init__(self, config: Config):
        self.config = config

        # Build timeout - must specify all 4 params (connect, read, write, pool)
        # Use a large read timeout for streaming (24 hours = 86400s)
        read_timeout = config.timeout_read if config.timeout_read else 86400.0

        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=config.timeout_connect,
                read=read_timeout,
                write=config.timeout_write,
                pool=10.0,  # pool timeout
            ),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=100),
        )

        # Initialize models cache if enabled
        self._models_cache: Optional[ModelsCache] = None
        if config.models_cache_seconds > 0:
            self._models_cache = ModelsCache(config.models_cache_seconds)

    async def close(self) -> None:
        """Close the HTTP client."""
        await self.client.aclose()

    def _get_upstream_headers(
        self, extra_headers: Optional[Dict[str, str]] = None
    ) -> Dict[str, str]:
        """Build headers for upstream request."""
        headers = {
            "Authorization": f"Bearer {self.config.upstream_api_key}",
            "Content-Type": "application/json",
        }
        # Forward optional headers if provided by client
        if extra_headers:
            for key in ["OpenAI-Organization"]:
                if key in extra_headers:
                    headers[key] = extra_headers[key]
        return headers

    def _rewrite_model(self, request_body: Dict[str, Any]) -> Dict[str, Any]:
        """Apply model mapping if configured. Does NOT add default model here."""
        body = dict(request_body)
        model = body.get("model")

        if model and model in self.config.model_map:
            mapped = self.config.model_map[model]
            body["model"] = mapped
            logger.debug(f"Mapped model {model} -> {mapped}")

        return body

    def _drop_unsupported_params(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Remove unsupported parameters if enabled."""
        if not self.config.drop_unsupported_params:
            return body

        dropped = []
        for param in self.config.unsupported_params:
            if param in body:
                del body[param]
                dropped.append(param)

        if dropped:
            logger.debug(f"Dropped unsupported params: {dropped}")

        return body

    def prepare_request_body(self, request_body: Dict[str, Any]) -> Dict[str, Any]:
        """Prepare request body for upstream: map model and drop params."""
        body = self._rewrite_model(request_body)
        body = self._drop_unsupported_params(body)
        return body

    async def forward_request(
        self,
        endpoint: str,
        request_body: Optional[Dict[str, Any]],
        stream: bool = False,
    ) -> Any:
        """
        Forward a request to upstream and return response.

        Args:
            endpoint: The endpoint path (e.g., '/chat/completions')
            request_body: The JSON body to forward
            stream: Whether this is a streaming request

        Returns:
            Either a dict (non-streaming) or StreamingResponse
        """
        url = f"{self.config.upstream_base}{endpoint}"
        headers = self._get_upstream_headers()

        # Prepare body
        if request_body is not None:
            body = self.prepare_request_body(request_body)
            data = json.dumps(body).encode("utf-8")
        else:
            data = None

        if self.config.log_body and data:
            logger.debug(f"Request body: {data.decode('utf-8')}")

        try:
            if stream:
                return await self._stream_request(url, headers, data)
            else:
                return await self._regular_request(url, headers, data)

        except httpx.TimeoutException as e:
            logger.error(f"Upstream timeout: {e}")
            raise HTTPException(status_code=504, detail="Upstream timeout")
        except httpx.ConnectError as e:
            logger.error(f"Upstream connection error: {e}")
            raise HTTPException(status_code=502, detail="Upstream connection error")
        except httpx.HTTPStatusError as e:
            # Upstream returned an error response
            logger.error(f"Upstream error: {e.response.status_code}")
            try:
                error_body = e.response.json()
            except Exception:
                error_body = {
                    "error": {"message": e.response.text, "type": "upstream_error"}
                }
            raise HTTPException(status_code=e.response.status_code, detail=error_body)
        except Exception as e:
            logger.exception("Unexpected error forwarding request")
            raise HTTPException(status_code=500, detail=f"Proxy error: {str(e)}")

    async def _regular_request(
        self,
        url: str,
        headers: Dict[str, str],
        data: Optional[bytes],
    ) -> Dict[str, Any]:
        """Make a regular (non-streaming) request."""
        response = await self.client.post(url, headers=headers, content=data)
        response.raise_for_status()
        return response.json()

    async def _stream_request(
        self,
        url: str,
        headers: Dict[str, str],
        data: Optional[bytes],
    ) -> StreamingResponse:
        """Make a streaming request and return SSE response."""

        async def stream_generator() -> AsyncIterator[bytes]:
            async with self.client.stream(
                "POST", url, headers=headers, content=data
            ) as response:
                # Check for error before streaming
                if response.status_code >= 400:
                    error_text = await response.aread()
                    try:
                        error_json = json.loads(error_text)
                        error_msg = json.dumps({"error": error_json})
                    except Exception:
                        error_msg = json.dumps(
                            {
                                "error": {
                                    "message": error_text.decode(
                                        "utf-8", errors="replace"
                                    ),
                                    "type": "upstream_error",
                                }
                            }
                        )
                    yield f"data: {error_msg}\n\n".encode("utf-8")
                    yield b"data: [DONE]\n\n"
                    return

                # Stream raw chunks
                async for chunk in response.aiter_bytes():
                    yield chunk

        return StreamingResponse(
            stream_generator(),
            media_type="text/event-stream",
        )

    async def get_models_passthrough(
        self, client_headers: Optional[Dict[str, str]] = None
    ) -> Response:
        """
        Fetch models list from upstream as strict passthrough.

        Returns the exact upstream response bytes, status code, and content-type.
        No filtering, transformation, or rewriting.
        """
        # Check cache first
        if self._models_cache is not None:
            cached = self._models_cache.get()
            if cached:
                logger.debug("Returning cached /v1/models response")
                data, content_type, status = cached
                return Response(
                    content=data,
                    status_code=status,
                    media_type=content_type,
                )

        url = f"{self.config.upstream_base}/models"
        headers = self._get_upstream_headers(client_headers)

        try:
            response = await self.client.get(url, headers=headers)

            # Get content-type from upstream, default to application/json
            content_type = response.headers.get("content-type", "application/json")

            # Get raw response bytes
            content = response.content

            # Cache only successful responses
            if self._models_cache is not None and response.status_code < 400:
                self._models_cache.set(content, content_type, response.status_code)
                logger.debug(
                    f"Cached /v1/models response for {self.config.models_cache_seconds}s"
                )

            # Return exact upstream response
            return Response(
                content=content,
                status_code=response.status_code,
                media_type=content_type,
            )

        except httpx.TimeoutException as e:
            logger.error(f"Upstream timeout fetching models: {e}")
            raise HTTPException(status_code=504, detail="Upstream timeout")
        except httpx.ConnectError as e:
            logger.error(f"Upstream connection error fetching models: {e}")
            raise HTTPException(status_code=502, detail="Upstream connection error")
        except Exception as e:
            logger.exception("Unexpected error fetching models")
            raise HTTPException(status_code=500, detail=f"Proxy error: {str(e)}")
