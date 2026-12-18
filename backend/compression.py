"""Response compression for the ASGI app: Brotli when the client accepts it,
gzip otherwise (Starlette's GZipMiddleware, unchanged).

Every byte a function sends to Vercel's CDN counts toward Fast Origin
Transfer, so the origin compresses. Brotli at quality 5 makes HTML pages about
15-20% smaller than gzip at level 5 for about the same CPU. Vercel's CDN caches
one copy per encoding (the responses carry ``Vary: Accept-Encoding``).

The Brotli responder reuses Starlette's IdentityResponder, which owns the
decisions (minimum size, excluded types, already-encoded and partial
responses, streaming); only the compression itself differs. Streamed chunks
are flushed one by one, so a streamed response arrives as it is produced.
"""
from __future__ import annotations

import brotli  # type: ignore[import-untyped]
from starlette.datastructures import Headers
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware, IdentityResponder
from starlette.types import ASGIApp, Receive, Scope, Send

BROTLI_QUALITY = 5


def accepts_brotli(accept_encoding: str) -> bool:
    """True when ``br`` is listed without ``q=0``."""
    for part in accept_encoding.split(","):
        token, _, params = part.strip().partition(";")
        if token.strip().lower() != "br":
            continue
        q = params.strip().lower()
        if q.startswith("q="):
            try:
                return float(q[2:]) > 0
            except ValueError:
                return False
        return True
    return False


class BrotliResponder(IdentityResponder):
    content_encoding = "br"

    def __init__(self, app: ASGIApp, minimum_size: int, *, quality: int,
                 exclude_content_types: tuple[str, ...]) -> None:
        super().__init__(app, minimum_size, exclude_content_types=exclude_content_types)
        self._compressor = brotli.Compressor(quality=quality)

    async def apply_compression(self, body: bytes, *, more_body: bool) -> bytes:
        out = self._compressor.process(body)
        out += self._compressor.flush() if more_body else self._compressor.finish()
        return out


class CompressionMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 5,
                 brotli_quality: int = BROTLI_QUALITY, *,
                 exclude_content_types: tuple[str, ...] = DEFAULT_EXCLUDED_CONTENT_TYPES) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.brotli_quality = brotli_quality
        self.exclude_content_types = exclude_content_types
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel,
                                    exclude_content_types=exclude_content_types)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and accepts_brotli(Headers(scope=scope).get("Accept-Encoding", "")):
            responder = BrotliResponder(self.app, self.minimum_size, quality=self.brotli_quality,
                                        exclude_content_types=self._gzip.exclude_content_types)
            await responder(scope, receive, send)
            return
        await self._gzip(scope, receive, send)
