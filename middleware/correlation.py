"""
Correlation ID Middleware for Request Tracking
"""
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
import uuid
import logging
import re
from contextvars import ContextVar
from typing import Optional

# Context variable to store correlation ID across async context
correlation_id_var: ContextVar[Optional[str]] = ContextVar('correlation_id', default=None)

logger = logging.getLogger(__name__)

HEADER_NAME = 'X-Correlation-ID'

# The inbound header is caller-controlled and is echoed back on the response and
# into every log record for the request. Only accept a conservative token shape;
# anything else (CR/LF, control chars, whitespace, unbounded length) is replaced
# with a fresh UUID rather than reflected.
CORRELATION_ID_PATTERN = re.compile(r'^[A-Za-z0-9._:-]{1,64}$')


def normalise_correlation_id(raw: Optional[str]) -> str:
    """
    Return a safe correlation ID.

    Keeps the caller's value when it is a plain token, otherwise mints a new UUID.
    """
    if raw and CORRELATION_ID_PATTERN.match(raw):
        return raw
    return str(uuid.uuid4())


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """
    Middleware to track requests with correlation IDs
    
    Features:
    - Generates or uses existing X-Correlation-ID header
    - Stores in context variable for access in nested calls
    - Adds to all responses
    - Logs correlation ID with every request
    """
    
    async def dispatch(self, request: Request, call_next):
        # Get or generate correlation ID
        correlation_id = normalise_correlation_id(request.headers.get(HEADER_NAME))
        
        # Store in context variable for access throughout request lifecycle
        token = correlation_id_var.set(correlation_id)
        
        # Add to request state for easy access
        request.state.correlation_id = correlation_id
        
        # Process request. A failure here propagates to the global exception
        # handler, which stamps the header itself via correlation_id_for().
        try:
            response = await call_next(request)
        finally:
            correlation_id_var.reset(token)
        
        # Add correlation ID to response headers
        response.headers[HEADER_NAME] = correlation_id
        
        return response


def get_correlation_id() -> str:
    """
    Get current correlation ID from context
    
    Returns:
        Correlation ID string, or 'no-correlation-id' if not set
    """
    return correlation_id_var.get() or 'no-correlation-id'


def correlation_id_for(request: Request) -> str:
    """
    Correlation ID for a request, usable from the global exception handler.

    Unhandled exceptions are turned into a response by Starlette's
    ServerErrorMiddleware, which sits outside this middleware - the context
    variable is already reset by then, so read request.state first and fall back
    to normalising the inbound header.
    """
    correlation_id = getattr(request.state, 'correlation_id', None)
    if correlation_id:
        return correlation_id
    return normalise_correlation_id(request.headers.get(HEADER_NAME))


class CorrelationIdFilter(logging.Filter):
    """
    Logging filter to add correlation ID to all log records
    """
    
    def filter(self, record):
        record.correlation_id = get_correlation_id()
        return True

