=== src/pacekeeper/_errors.py
title: Errors with clear names
summary: The five errors the library can raise. They share one parent, so you can catch them one by one or all at once.
@ from __future__
# The parent of all errors
`except PacekeeperError` catches everything this library raises. Each error also knows the key it happened on.
> *, key :: The star means `key` must be written by name: `key="api"`.
learn: `from __future__ import annotations` lets us write modern type hints without Python running them.
@ class QueueFullError
# Refused, dropped, cleared
Three ways a call can fail without ever starting. The class body is only a description, because the name says it all.
@ class ClosedError
# Closed and timed out
> PacekeeperError, TimeoutError :: Two parents. Code that already catches Python's own `TimeoutError` keeps working.

=== src/pacekeeper/_window.py
title: The rule at the heart of it all
summary: Remembers when the last calls started and answers one question: when may the next one start? This is the promise "never more than 10 per second".
@ from __future__
# Two tools
`deque` is a list that is quick at both ends. Old times leave on the left, new ones join on the right.
@ class StartWindow
# Reserve first, write down later
Telling a call "go" and the call really starting are two different moments. So a place is reserved first, and the time is written down only when the call begins.
**Half-open** means: a start at second 0 counts until just before second 1. At exactly 1 it is free again.
why: Imagine the program is busy for half a second between the two moments. Counting from "go" would free the place too early, and the server would see too many calls.
@ __slots__
# What it remembers
> _reserved = 0 :: Places promised to calls that have not begun yet.
> -math.inf :: "There was never a start". It makes later comparisons work without a special case.
learn: `__slots__` lists the only fields an object may have. It saves memory and catches typos.
@ @property
# The newest start
Used to decide when a key can be forgotten.
@ def _prune
# Throw away old times
Remove every start that has left the window. They are in order, so it can stop at the first one that still counts.
@ def next_allowed_at
# When may the next call start?
Count real and reserved places. If there is room, the answer is "now". Otherwise it is when the oldest start leaves.
> else math.inf :: Every place is only reserved, so no time is known yet. A call must begin or give up first.
@ def reserve
# The three moves
Promise a place, turn the promise into a real start, or give it back because the call was cancelled in time.
@ def used
# How full is it?
Used for statistics.
? Limit 1, window 10 s. A place is reserved at 0, but the call begins at 3. When may the next one start?
* At 13
- At 10
- At 3
because: The window counts from the real start, which `commit` wrote down at 3.

=== src/pacekeeper/_queue.py
title: A waiting line with priorities
summary: Holds the calls that cannot start yet. Urgent calls go first, and calls with the same priority keep the order they came in.
@ from __future__
# Tools for sorted lists
`bisect` finds a place in a sorted list quickly. `insort` also inserts there.
@ T = TypeVar
# One line per priority
A dictionary from priority to a line, plus a sorted list of the priorities in use.
why: A normal `dict` keeps its order too. But finding its first item gets slower when many were removed from the front, which is exactly what a queue does. `OrderedDict` does not have that problem.
learn: `Generic[T]` means the queue works for any type of item, and the type checker remembers which.
@ def __len__
# How many are waiting
This makes `len(queue)` work. It also makes `if queue:` false when it is empty.
@ def push
# Join the line
Find the line for this priority, or make one, and add the item at its end.
> = None :: Only the keys matter. The dictionary is used as an ordered set.
@ def peek
# Look at both ends
`peek` shows who goes next. `peek_lowest` shows who must leave when the queue is full.
> self._priorities[index] :: Index -1 is the last item, so the highest priority.
@ def remove
# Leave the line
Works from any position, for example when a waiting call is cancelled. An empty line is deleted.
> return False :: Removing twice is harmless.
@ def drain
# Empty the line
Returns everyone who was waiting, so each can be told.
? Calls arrive in this order: A (priority 0), B (priority 5), C (priority 0). Who starts first?
* B, then A, then C
- A, then B, then C
- B, then C, then A
because: Higher priority first. A and C are equal, so A keeps its place before C.

=== src/pacekeeper/_events.py
title: Announcements to listeners
summary: Lets other code say "tell me when a call starts". Each event is a small class. If a listener has a bug, the pacer keeps working.
@ from __future__
# Short lists of words
All the ways a call can end, and the three reasons for a pause.
learn: `Literal` means the value must be one of these exact words. The type checker finds typos.
@ @dataclass(frozen=True
# The parent of all events
Every event has a key.
learn: `@dataclass` writes the boring parts of a class for you. `frozen=True` means nobody can change it later.
@ @dataclass(frozen=True
# A call joins the queue
Also announced when the call can start at once. A call that is cancelled while waiting has `Queued` and `Done` but no `Started`.
@ @dataclass(frozen=True
# A call may go
`wait` is how long the call stood in the queue.
@ @dataclass(frozen=True
# The end of a call
The `result` is one of the words from the top of the file.
> duration: float | None :: `None` means the function never ran.
@ @dataclass(frozen=True
# The server refused a call
It says how long the server asked us to wait, if it said so, and whether that caused a pause.
@ @dataclass(frozen=True
# Paused
A longer pause is announced again with its new end.
@ @dataclass(frozen=True
# Resumed, idle and errors
`ErrorEvent` tells you about bugs in your own listeners or detector.
@ EVENT_TYPES
# The full list
Used to reject a wrong event when you subscribe.
@ class Emitter
# Subscribe
Each event class has a list of listeners. The returned function unsubscribes again.
> inspect.iscoroutinefunction :: An `async` listener would never run, because nobody awaits it. So it is refused with a clear message.
@ def off
# Unsubscribe
Unsubscribing twice is harmless.
@ def emit
# Announce
Calls every listener, one after another.
> tuple(self._listeners :: A copy. A listener may unsubscribe while we are still going through the list.
> if not isinstance(event, ErrorEvent) :: An error in an error listener is dropped. Otherwise it would report itself forever.

=== src/pacekeeper/_detect.py
title: Reading what the server says
summary: Turns a finished call into simple answers: were we refused, and how long should we wait? Servers write this in many ways, and this file understands them strictly.
@ from __future__
# Tools
Everything here comes with Python.
@ @dataclass
# How a call ended
Either a value or an error. `ok` tells you which.
@ class Detector
# What a detector must offer
Only one method is required, so you can write a detector for any client. The other two are described in the text.
learn: A `Protocol` describes a shape. Any object with this method fits. It does not need to inherit from anything.
@ _DAY_SHORT
# Building blocks for dates
Small text patterns that are put together below.
> ?P<month> :: Gives this part a name, so it can be read as `match["month"]`.
@ # RFC 9110
# Three date styles
The HTTP standard allows three ways to write a date, two of them old. A receiver must understand all of them.
> _EPOCH_SECONDS_FROM :: Some servers send "seconds to wait", others the date as seconds since 1970. A number this big must be a date.
@ def _parse_http_date
# Read a date: the year
The first pattern that fits wins. Old dates have a two-digit year, and "77" could be 1977 or 2077. The rule: more than 50 years ahead means the past century.
> p.fullmatch(value) :: The whole text must fit, with nothing extra around it.
@ month, day =
# Read a date: check it
> second > 60 :: 60 is allowed, because of leap seconds.
> date(year, month, day) :: Raises an error for days that do not exist, such as 31 November.
> calendar.timegm :: Turns the parts into seconds since 1970.
@ def parse_retry_after
# Read a Retry-After header
Either seconds or a date. A date in the past means "no need to wait", which is 0. Anything unclear is `None`.
why: `0` and `None` are different. `0` means the server asked for no wait. `None` means it did not say.
@ def is_number
# Is it really a number?
> not isinstance(value, bool) :: In Python, `True` counts as the number 1. Here that would hide a mistake.
@ def resolve_retry_after
# Accept what a detector returns
A number is already seconds. A text is a header that still has to be read. Everything else is "not given".
@ def read_header
# Read one header, from any client
Most clients have headers with a `get()` that ignores upper and lower case. A plain `dict` does not, so there is a second try.
> value.decode("latin-1") :: Some clients give bytes instead of text.
@ def _from_rate_limit_field
# The modern header
Reads `"default";r=0;t=30`. Here `r` is how many requests remain, and `t` is seconds until reset. If several policies are used up, the longest wait counts.
@ def quota_reset
# Any quota header
Tries the modern header first, then two older families. It returns a wait only when **nothing** is left.
> seconds -= now :: It was a date, so make it a wait.
@ class HttpDetector
# One detector for many clients
It never imports httpx, aiohttp or requests. It only looks for the fields they have in common.
@ @staticmethod
# Find the response
A call can return a response, or raise an error that has the response inside. For aiohttp the error itself has the status.
> # Compare with None :: `if response:` would be wrong here. A `requests` response with an error status counts as false.
@ def is_remote_rate_limit
# The three answers
httpx and requests say `status_code`, aiohttp says `status`. The rest is done by the functions above.
? The server answers `Retry-After: soon`. What does `parse_retry_after` return?
* None
- 0
- It raises an error
because: It is neither a number nor a valid date, so nothing useful was said. `None` lets `fallback_pause` take over.

=== src/pacekeeper/_options.py
title: The strict doorman
summary: Checks every setting before it is used and explains mistakes clearly. After this file, the rest of the code can trust its input.
@ from __future__
# Limits and words
> MAX_LIMIT :: The window stores one number per allowed start, so there is a sensible maximum.
@ class KeyOptions
# What a keys function may return
A dictionary where every entry is optional.
learn: A `TypedDict` is a normal `dict`. Only the type checker knows which names and types belong in it.
@ def _is_int
# Small checks
> not isinstance(value, bool) :: `limit=True` is surely a mistake, although Python would accept it as 1.
> math.isfinite :: Refuses infinity and "not a number".
@ @dataclass
# The settings of one key
Every field has a value, so later code needs no "what if it is missing".
> kw_only=True :: All values must be given by name.
@ def validate
# One helper for all messages
Every message has the same form: which option, where, what was expected, what came.
@ check(
# Check the numbers
`None` means "no limit" for the two that allow it.
@ check(self.overflow
# Check the words, the detector, and settings that need each other
Turning on a pause without a detector would do nothing, so it is an error instead of a silent surprise.
> not isinstance(self.detector, type) :: Finds `HttpDetector` written without the `()`.
@ check(is_non_negative
# Check the pause lengths
`fallback_pause` makes sense only when pausing is on.
@ def override
# Mix the general and the special settings
Start with the pacer's settings, put the key's own ones on top, and check the result.
> if unknown := :: Finds typos and shows the right names.
> {**merged, **override} :: Both dictionaries joined. The right one wins.
? What happens with `Pacer(limit=5, interval=1, max_concurent=2)`?
* A TypeError, right away
- It works and ignores the typo
- It fails at the first call
because: The pacer's options are named arguments, so Python itself refuses an unknown name.
