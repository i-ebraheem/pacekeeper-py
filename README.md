# pacekeeper-py

Pace outgoing asyncio calls so your program stays under a remote service's
rate limit.

Wrap each call in `run()`. The pacer starts it only when that keeps you inside
your limits: at most `limit` starts in any rolling `interval`, and at most
`max_concurrent` calls running at once. Each key (usually an API host) has its
own limits and queue. The pacer can also pause a key when the server answers
`429` with a `Retry-After` header.

It never retries a call and never changes its result. It has no dependencies,
is fully typed, and needs Python 3.11 or newer. This is the Python version of
the JavaScript package
[`@iebraheem/pacekeeper`](https://github.com/i-ebraheem/pacekeeper).

```sh
pip install pacekeeper-py
```

The package is `pacekeeper-py`; the module you import is `pacekeeper`.

## Quick start

```python
import asyncio
import httpx
from pacekeeper import HttpDetector, Pacer


async def main(urls):
    # The API allows 10 requests per second.
    async with (
        httpx.AsyncClient() as client,
        Pacer(limit=10, interval=1, detector=HttpDetector(), pause_on_retry_after=True) as pacer,
    ):
        return await asyncio.gather(*(pacer.run(client.get, url) for url in urls))
```

With 50 URLs, 10 requests start at once. Each later request starts as soon as
the request that started one second before it leaves the window.

`run(fn, *args)` calls `fn(*args)` and awaits it. For keyword arguments, use a
lambda: `pacer.run(lambda: client.get(url, params=params))`. Pass the function,
not its result: `pacer.run(client.get(url))` is a `TypeError`.

To pace a function everywhere it is called, decorate it:

```python
github = pacer.key("api.github.com")


@github.wrap
async def get_user(name): ...


@github.wrap(priority=1, timeout=10)
async def get_urgent(name): ...
```

Blocking code needs a thread, or it would stop the whole event loop:
`await pacer.run(asyncio.to_thread, requests.get, url)`.

**All durations are in seconds.**

## Options

| Option                     | Default    | Meaning                                                                      |
| -------------------------- | ---------- | ---------------------------------------------------------------------------- |
| `limit`                    | required   | starts allowed per window, 1 to 1 000 000                                    |
| `interval`                 | required   | window length                                                                |
| `max_concurrent`           | `None`     | calls allowed to run at once; `None` means no limit                          |
| `max_queue_size`           | `None`     | calls allowed to wait, per key; `None` means no limit                        |
| `overflow`                 | `"reject"` | when the queue is full: `"reject"` the new call or `"drop_oldest"`           |
| `detector`                 | `None`     | recognizes rate-limit responses                                              |
| `pause_on_retry_after`     | `False`    | pause the key when a rate limit carries `Retry-After`                        |
| `max_retry_after`          | `60`       | upper bound for one server-requested pause                                   |
| `fallback_pause`           | `None`     | pause this long when a rate limit has no valid `Retry-After`                 |
| `pause_on_quota_exhausted` | `False`    | pause until the quota resets when a response says none is left               |
| `keys`                     | `None`     | function from a key to its overrides                                         |
| `evict_idle_after`         | `60`       | forget a key's state after this long unused; `None` means never              |

The limit counts **starts**, not running calls. The window is half-open: a call
that started exactly `interval` ago no longer counts. `max_concurrent` is
checked independently.

The default queue is unbounded, so a producer faster than the limit grows it
without end. Set `max_queue_size` if that can happen. `"drop_oldest"` removes
the oldest call of the lowest priority, unless the new call's priority is lower
still. With `max_queue_size=0`, a call is accepted only if it can start at once.

## Keys

Calls on different keys never wait for each other. `pacer.run()` uses the key
`""`. Keys are never declared in advance; `keys` is asked for a key's settings
when its state is created:

```python
limits = {
    "api.github.com": {"limit": 80, "interval": 60},
    "slow.example.com": {"limit": 1, "max_concurrent": 1},
}
pacer = Pacer(limit=10, interval=1, keys=limits.get)
await pacer.key("api.github.com").run(client.get, url)
```

A key's state is removed after `evict_idle_after` without use, once nothing is
queued or running, no pause is active and its window is empty. This never
changes how calls are paced. The next call creates it again and asks `keys`
again. A handle from `pacer.key()` keeps working across removals.

Derive keys from a bounded set, not from untrusted input.

## Cancelling, timeouts and priority

```python
await pacer.run(client.get, url, priority=1, timeout=10)
```

- `fn` runs in the task that called `run()`. **Cancelling that task cancels the
  call**: a queued call leaves the queue and uses no start; a running call is
  cancelled like any other coroutine. `asyncio.timeout()` around `run()` limits
  waiting and running together.
- `timeout` counts from when the call **starts**. It cancels `fn` and raises
  `CallTimeoutError`, which is also a built-in `TimeoutError`.
- Higher `priority` starts first; equal priorities start in arrival order.
- A thread started by `asyncio.to_thread` cannot be cancelled. It runs on in
  the background after its call was cancelled.

## Detecting the server's rate limit

`HttpDetector()` understands httpx, aiohttp, requests and similar clients, and
imports none of them. It checks the returned response, and also the error that
`raise_for_status()` raises. Return the response itself from `fn`, not
something derived from it. `HttpDetector(statuses=[429, 503])` changes which
statuses count.

- **`pause_on_retry_after`** stops the key until the `Retry-After` time, given
  as seconds or as an HTTP date. The failed call is passed back unchanged. The
  pause begins before you get the result, so a retry you make straight away
  waits for it.
- **`pause_on_quota_exhausted`** reads the rate-limit headers of every response
  and pauses once nothing is left. It understands `RateLimit`
  (`"default";r=0;t=30`), `RateLimit-Remaining` / `-Reset`, and
  `X-RateLimit-Remaining` with `-Reset-After` or `-Reset`.
- Both are capped by `max_retry_after`, so a wrong header cannot stop a key for
  hours. Raise it if your API's quota resets less often.

For another client, write a detector. Only the first method is required:

```python
class MyDetector:
    def is_remote_rate_limit(self, outcome):
        return isinstance(outcome.error, MyApiError) and outcome.error.code == 429

    def retry_after(self, outcome):  # seconds, a raw header string, or None
        return outcome.error.retry_after

    def quota_exhausted_for(self, outcome, now):  # seconds until reset, or None
        return None
```

`outcome.value` is what the call returned and `outcome.error` what it raised.
A detector that raises never affects the call.

You can also pause a key yourself:

```python
api = pacer.key("api.example.com")
api.pause(30)  # start nothing for 30 s; extends an active pause, never shortens it
api.resume()  # end the manual pause
api.clear_pause()  # end a Retry-After or quota pause
```

## Events and stats

```python
from pacekeeper import ErrorEvent, RemoteRateLimited

unsubscribe = pacer.on(RemoteRateLimited, lambda e: print(e.key, e.retry_after))
pacer.on(ErrorEvent, lambda e: print(e.source, e.error))
```

| Event               | Fields besides `key`          | When                                             |
| ------------------- | ----------------------------- | ------------------------------------------------ |
| `Queued`            | `priority, queued`            | a call is accepted                               |
| `Started`           | `wait, running`               | a call is let go                                 |
| `Done`              | `result, wait, duration`      | a call ends; `duration` is `None` if it never ran |
| `RemoteRateLimited` | `retry_after, paused_until`   | the detector reported a rate limit               |
| `Paused`            | `reason, until`               | a pause starts, or its end moves later           |
| `Resumed`           |                               | a key stops being paused                         |
| `Idle`              |                               | nothing is queued or running any more            |
| `ErrorEvent`        | `error, source`               | a detector or a listener raised                  |

`Done.result` is `"succeeded"`, `"failed"`, `"timed_out"`, `"cancelled"`,
`"dropped"`, `"cleared"` or `"closed"`. `until` and `paused_until` are on the
`time.time()` scale. Listeners are plain functions, called synchronously. One
that raises never affects calls or other listeners. Without an `ErrorEvent`
listener these errors are silent, so add one.

`pacer.key(k).stats()` returns one key's `PacerStats`, and `pacer.stats()` one
for every key that has state.

## Shutting down

`async with Pacer(...)` closes the pacer at the end of the block: queued calls
fail with `ClosedError` and running calls are allowed to finish. If the block
raised, running calls are cancelled instead. By hand:

```python
await pacer.aclose()  # wait for running calls
await pacer.aclose(cancel_running=True)  # cancel them; their callers get ClosedError
```

`clear_queue()` rejects queued calls with `ClearedError` and keeps the pacer
open. `await pacer.wait_idle()` waits until nothing is queued or running.

## Errors

| Class              | When                                            |
| ------------------ | ----------------------------------------------- |
| `QueueFullError`   | the queue is full and the new call is rejected  |
| `DroppedError`     | a queued call is removed by `"drop_oldest"`     |
| `ClearedError`     | a queued call is removed by `clear_queue()`     |
| `ClosedError`      | the pacer is or becomes closed                  |
| `CallTimeoutError` | `timeout` ran out                               |

All extend `PacekeeperError` and have a `key` attribute.

## What it does not promise

- **That a 429 never happens.** The pacer controls when calls leave this
  process. Network delay and the server's own counting can still differ, so
  stay a little below the documented limit.
- **Limits across processes, threads or event loops.** A pacer belongs to the
  event loop it is first used on and is not thread-safe. N processes allow N
  times the limit.
- **Retries or backoff.** You decide whether to retry.

## Coming from the JavaScript package

| JavaScript                           | Python                                      |
| ------------------------------------ | ------------------------------------------- |
| `intervalMs: 1000`                   | `interval=1` (seconds everywhere)           |
| `signal`                             | cancel the task                             |
| `timeoutMs` aborts a signal          | `timeout` cancels `fn` and raises           |
| `fetchDetector()`, `axiosDetector()` | `HttpDetector()`                            |
| `pacer.on('started', …)`             | `pacer.on(Started, …)`                      |
| `dispose({ abortRunning: true })`    | `aclose(cancel_running=True)`               |
| `DisposedError`, `TimeoutError`      | `ClosedError`, `CallTimeoutError`           |
| `Infinity`                           | `None`                                      |

## License

MIT
