"""Keep bounded blocking work inside its caller's admission guard."""
import asyncio


async def guarded_thread(func,*args):
    # asyncio.to_thread cannot terminate a thread after it has started.
    # Keep the caller's guard held even when cancellation is repeated.
    task=asyncio.create_task(asyncio.to_thread(func,*args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        # Retrieve any late exception without turning cancellation into success.
        if not task.cancelled():
            task.exception()
        raise
