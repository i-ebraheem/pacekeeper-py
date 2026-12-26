=== src/pacekeeper/_lane.py
title: The engine room
summary: One lane is everything about one key: its queue, its start window, its running calls, its pauses and one timer. If you understand `_pump`, you understand the project. Take your time here.
@ from __future__
# The parts it uses
The lane puts together all the small files you have read.
@ T = TypeVar
# A snapshot of one key
What `stats()` returns. The defaults describe a key that was never used.
@ class _State
# Four stations
A call waits, is told "go", runs, or leaves without running.
why: Between "go" and running, a call can still be cancelled. That case needs its own station, or a place in the window would be lost.
@ class _Call
# One call, from birth to end
The record that travels through the queue. It does not hold your function. That stays in your own task.
> self.slot = slot :: The call sleeps on this. Filling it wakes the call up.
> self.scope :: Exists only while the call runs. It can cancel the call.
learn: A **future** is an empty box for a result. A task can wait until someone fills it.
@ class Lane
# In your own task
The lane never starts a task. Your function runs in the task that called `run()`.
why: Then `task.cancel()`, `asyncio.timeout()` and context variables work exactly as Python programmers expect.
@ def __init__
# What a lane needs to be born
The pacer passes in its loop and two functions to call back. The lane never imports the pacer.
@ self._queue: PriorityQueue
# What is waiting and what is running
> _waiting: OrderedDict :: In order of arrival, so the first one has waited longest.
> self._busy = False :: Remembers whether work was going on, so `Idle` is announced only once.
@ # Pause end times
# Three reasons to pause
You paused it, the server said wait, or the quota is used up. Each has its own end time, and the latest one counts.
> _reported_pause :: What we last told the listeners, so we do not repeat ourselves.
@ self._closed = False
# Shutdown, timer and pump flags
> self._timer :: One timer per lane, no matter how many calls are waiting.
> def idle :: Nothing waits and nothing runs.
@ # -----
# A call arrives
Check for room, join the queue, announce it, and pump. Then sleep until the slot is filled.
> self._pump() :: Perhaps it can start right now. The pump decides.
> await call.slot :: If the slot is already filled, this does not wait at all.
> except BaseException :: The wait was cancelled, or the call was thrown out of the queue.
why: Even a call that can start at once goes through the queue. There is only one way to start, so there is only one place for the rules.
@ def _has_room
# Is there room?
Usually yes. When the queue is full, either refuse the new call or drop the oldest, least important one.
> if not self._queue :: Happens with `max_queue_size=0`. The call is fine if it does not need to wait.
> priority < lowest :: Never drop a more important call for a less important one.
@ def _can_start
# The three gates
A call may start only if nothing is paused, not too many are running, **and** the window has room.
@ def _remove
# Leave without running
Cancelled, dropped, cleared or closed: a call that has not been told "go" leaves through here.
> if call.slot.cancelled() :: Its task was cancelled a moment ago and has not noticed yet.
> set_exception(error) :: Wakes the caller with this error.
@ def _abandon
# The wait ended badly
What to do depends on the station.
> self._window.release() :: It was told "go" but never ran. Give the place back.
> call.slot.exception() :: Looks at the error once, so asyncio does not warn that nobody read it.
@ def _grant
# Tell a call to go
Reserve a place, count it as running, fill the slot, and announce it.
watch: Change the state first, announce last. Listeners run immediately and may call back into this lane.
@ async def _execute
# The call wakes up
Now the start is real, so write down the exact time.
> self._window.commit :: The reserved place becomes a real start.
> if call.closing :: The pacer was closed in the short moment before this. Do not begin.
@ raised_by_fn = False
# Run your function
This is where your code runs, inside a time limit. With `timeout=None` there is no limit, but the scope can still be used to cancel.
> inspect.isawaitable :: Catches a normal function by mistake. It would have blocked the whole program.
> raised_by_fn = True :: Remembers that the error came from your function, not from our time limit.
@ except TimeoutError
# Whose timeout was it?
Your function can raise its own `TimeoutError`. That one is passed on unchanged. Otherwise our scope did it: the time is up, or the pacer is closing.
@ except Exception
# All other endings
Failed, cancelled or succeeded. Each path calls `_finish` once and passes the result on unchanged.
> except BaseException :: Cancellation is not a normal `Exception` in Python, so it needs its own branch.
@ def _finish
# The call is over
The order matters. Ask the detector, free the place, announce it, and pump again. The caller sees the result after all of this.
> self._pump() :: A place is free, so the next call may start.
@ # -----
# Ask the detector
Two separate questions: were we refused, and is the quota used up?
> limited is True :: Only a real `True` counts, not a value that merely looks true.
> min(reset :: Never longer than the cap.
@ def _on_rate_limited
# The server said "too many"
Use the server's delay, or the fallback, but never more than the cap.
> max(self._retry_until :: Two pauses at once do not add up. The later end wins.
@ def _ask
# Never trust a detector
Detectors are written by users and may have bugs. An error is reported, and the call goes on as if the answer was "nothing".
@ # -----
# Pause and continue by hand
Each function changes an end time and pumps. The pump works out what that means.
`resume()` ends only your own pause. Ending a pause the server asked for needs `clear_pause()`, so it cannot happen by accident.
@ def _pause_end
# Which pause counts?
The latest end wins. If two end together, "manual" is named first.
> def _to_wall :: The lane measures with a stopwatch, but people want a real time.
@ def _update_pause_state
# Tell listeners about pauses
Compare what is true now with what was last announced. Speak only when it changed.
@ # -----
# Take a snapshot
Collects the numbers for `stats()`. It changes nothing.
> next(iter(self._waiting), None) :: The first item, or `None` when there is none.
@ def clear_queue
# Clear and close
`clear_queue` rejects what waits. `close` does that too, stops the timer, and lets nothing new begin.
@ def cancel_running
# Stop running calls
Moves the end of each call's time limit to "now". asyncio then cancels it for us.
> elif not scope.expired() :: Its own timeout is already doing the job.
why: Using the time limit means only your function is cancelled. The task that called `run()` lives on and gets a `ClosedError`.
@ def _check_idle
# Is everything quiet?
Announces `Idle` once.
@ # -----
# The pump: may I run?
**This is the heart.** Whenever anything changes, the pump is called. It starts everything that is allowed to start.
> if self._pumping :: A listener can call back in while the pump is working. Then we only note "go round again".
@ self._pumping = True
# The pump: the loop
Look at the first call in the queue. If all three gates are open, let it go and look at the next. Stop at the first closed gate.
> if call.slot.done() :: Its caller was cancelled, so skip it.
> self._reschedule(now) :: Nothing more can start now, so set the alarm for later.
why: The lane never checks "is it time yet?" again and again. It reacts to changes and sets one alarm.
@ def _clear_timer
# Set the alarm
There is at most one. If the right one is already set, leave it.
@ def _next_wake
# When to wake up next
Work out the next moment when something can happen.
> # a finishing call pumps :: No alarm needed. The next call that ends will pump.
> return self._evict_at() :: Nothing to do at all, so plan to be forgotten.
@ def _evict_at
# When may this lane be forgotten?
After the window is empty, the key was unused long enough, and no pause is active.
why: A fresh lane then behaves exactly like the old one, so forgetting it cannot break the limit.
@ def _on_timer
# The alarm rings
Report a pause that just ended. Then either say goodbye or pump.
? Ten calls wait because of `max_concurrent`. What wakes the lane?
* A running call that finishes
- A timer
- A loop that checks all the time
because: `_finish` calls `_pump`. No time is known in advance, so a timer would not help.
? A call was granted its slot and is cancelled before its task wakes up. What happens to its place in the window?
* It is given back
- It is used up
- The lane stops
because: `_abandon` calls `release()`. The function never ran, so the server saw nothing.
? Your function raises its own `TimeoutError`. What does the caller of `run()` get?
* The same error, unchanged
- A `CallTimeoutError`
- `None`
because: `raised_by_fn` tells the two cases apart.

=== src/pacekeeper/_pacer.py
title: The front desk
summary: The class you create with `Pacer(...)`. It checks the input, finds the right lane for a key, and leaves the hard work to the lane.
@ from __future__
# Everything comes together
> ParamSpec :: Lets the type checker remember the exact arguments of your function.
> DEFAULT_KEY = "" :: The key for `pacer.run()` when you name none.
@ def _validate_call
# Check one call
> inspect.iscoroutine(fn) :: The most common mistake: `run(client.get(url))` instead of `run(client.get, url)`. The message shows the fix.
> fn.close() :: Avoids a second, confusing warning from Python.
@ class _Runner
# Shared by pacer and handle
Both offer `run` and `wrap`. They are written once here, and each class only says how a call reaches its lane.
> raise NotImplementedError :: The two classes below replace this.
@ async def run
# run()
The function everyone uses. It is short because the lane does the work.
> /, :: Arguments before the slash cannot be given by name, so your function's arguments never clash with ours.
> *args: *Ts :: Passed on to your function, with their types.
@ @overload
# wrap(): two ways to write it
`@api.wrap` and `@api.wrap(timeout=5)` are different calls in Python. The two `@overload` descriptions tell the type checker about both. The third function is the real one.
@ if fn is None
# wrap(): how it works
Without a function, return something that waits for one. With a function, return a copy that goes through the pacer.
> functools.wraps(fn) :: The copy keeps the name and description of the original.
@ class KeyHandle
# A handle for one key
It stores only the pacer and the name, and looks the lane up each time. That is why it never goes stale.
@ def stats
# Ask without creating
Looking at a key never makes a lane. Only `run` and `pause` do.
@ def pause
# Controls for one key
> self._pacer._lane_for(self.key).pause :: Creates a lane if needed, because the pause must be remembered.
> (lane := :: Fetch and check in one line. With no lane there is nothing to do.
@ class Pacer
# What a pacer promises
It belongs to one event loop. It is not safe to share between threads.
@ def __init__
# The options
The star means every option must be written by name. Nobody has to remember the order.
@ self._options = ResolvedOptions
# Check them now
A mistake is found when the pacer is made, not at the first call.
@ self._keys = keys
# What it stores
Mainly a dictionary from key to lane.
> self._loop :: Not known yet. A pacer can be created before the program's loop runs.
@ async def __aenter__
# async with
This makes `async with Pacer(...) as pacer:` work. At the end of the block the pacer closes.
> exc_type is not None :: The block failed, so do not make people wait for slow calls to see the error.
@ @property
# Handles and events
Small functions that check their input and pass it on.
@ def stats
# All keys at once
> list(self._lanes.values()) :: A copy, because clearing may change the dictionary.
@ async def aclose
# Close everything
Refuse new calls, reject waiting ones, and wait for the running ones. Calling it twice is fine.
watch: Never call it from inside a paced call. The call would wait for the pacer, and the pacer for the call.
@ # -----
# From run to the lane
Check the input, check that the pacer is open, find the lane, go.
@ def _lane_for
# Find or create a lane
The first call for a key asks your `keys` function for its settings and creates the lane.
> elif self._loop is not loop :: Timers belong to one loop. Using another would fail in strange ways, so say it clearly.
> None if key == DEFAULT_KEY :: The default key is never forgotten.
@ def _evict
# Messages from the lanes
A lane asks to be forgotten, or announces something. `Idle` may also wake those who wait for quiet.
> is lane :: Remove it only if it is still the same lane.
@ def _is_idle
# Is it quiet?
One key, or every key when `key` is `None`.
@ async def _wait_idle
# Wait for quiet
Sleep on a future until it is filled.
> finally :: If the waiting is cancelled, do not leave the future in the list.
@ def _wake_idle_waiters
# Wake those who wait
Called after each `Idle`. Wake only the ones whose key is quiet now.
? What does `pacer.key("github")` create?
* Only a small handle
- A lane with a queue
- A timer
because: The lane is created at the first `run()` or `pause()`.

=== src/pacekeeper/__init__.py
title: The front door
summary: Lists exactly what users of the package may import. Files that start with an underscore are private and can change freely.
@ """Pace outgoing
# Collect the public names
They come from the private files, so users never need to know where something lives.
@ __all__
# The official list
The names that `from pacekeeper import *` would give you.
watch: Adding a name here is a promise to keep it. Internal helpers such as `Lane` stay out.
