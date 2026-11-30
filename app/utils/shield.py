"""Writes that must land while their caller is being cancelled."""

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import Any

_PENDING: set[asyncio.Future[Any]] = set()
"""Held so each write finishes even if nothing awaits it any more."""


async def finish_shielded(write: Coroutine[Any, Any, None]) -> None:
    """Run ``write`` to the end from a cancelled caller.

    Stop or a disconnect keeps cancelling the request, so an awaited write
    would be cancelled before it lands. This one runs as its own task; the
    caller waits for it unless cancelled again.
    """
    task = asyncio.ensure_future(write)
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.shield(task)
