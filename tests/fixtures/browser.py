"""Playwright route interception helpers for browser engine tests."""
# Usage in tests:
#   async with intercept_routes(page, {"https://www.spokeo.com/optout": spokeo_html}) as page:
#       await run_broker_form(broker, profile, config, page=page)

from typing import Any


def make_route_handler(body: str, content_type: str = "text/html") -> Any:
    """Return a Playwright route handler that serves static HTML."""

    async def handler(route: Any) -> None:
        await route.fulfill(status=200, content_type=content_type, body=body)

    return handler
