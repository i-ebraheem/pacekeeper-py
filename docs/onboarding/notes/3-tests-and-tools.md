=== examples/httpx_client.py
title: Example with httpx
summary: Fetches any number of web pages, with one pace per host. A good file to copy from.
@ """Fetch many
# What it needs
Give it web addresses on the command line.
@ async def main
# Open, listen, fetch
Both the client and the pacer are closed at the end of the block.
> .run(client.get, url, timeout=10) :: `timeout` belongs to `run`, not to `client.get`.
> asyncio.gather :: Creates all calls at once. The pacer decides when each one starts.
@ if __name__
# Start the program
This part runs only when the file is started directly.

=== tests/helpers.py
title: A world where waiting is free
summary: An event loop with a pretend clock. When everything sleeps, it jumps straight to the next alarm. A test about one hour takes no time, and all times are exact.
@ """A virtual-time
# A fixed date
> WALL = :: Every test starts on 1 January 2026, so results never change.
@ class VirtualLoop
# The trick
A normal loop asks the system to sleep until the next alarm. This one replaces that question: it adds the sleeping time to its own clock and returns at once.
> if timeout is None :: Nothing will ever happen again. A normal loop would hang forever, this one says so.
@ def virtual
# Run a test in that world
A decorator that gives each test its own fresh loop.
learn: A decorator takes a function and returns another one in its place.
@ def now
# Small helpers
> async def settle :: Lets everything that is ready run, without moving time.
> class Response :: Looks enough like an HTTP response for the detector.

=== tests/conftest.py
title: Setup for every test
summary: pytest loads this file by itself. It connects the calendar clock to the pretend clock.
@ from __future__
# One fake clock
> autouse=True :: Every test gets this without asking.
> gmtime = staticmethod :: The rest of the `time` module that is needed stays real.

=== tests/test_units.py
title: Tests: the small parts
summary: Window, queue, emitter, errors and options. Read these first, they are short.
tests: auto
=== tests/test_detect.py
title: Tests: reading headers
summary: A long list of good and bad header values. When you wonder what the parser accepts, look here.
tests: auto
=== tests/test_pacer.py
title: Tests: the whole pacer
summary: Every promise of the README, with exact times. `assert starts == [0, 0, 1, 1, 2]` means: two calls at once, two after a second, one after two.
tests: auto
=== tests/test_properties.py
title: The robot tester
summary: The strongest test. It invents 400 random programs of calls, cancels and pauses, and checks the promises of the library. Read it last.
@ """Random programs
# Exact time steps
> TICK = 1 / 64 :: Computers cannot store 0.1 exactly, but they can store 1/64. So sums of these are exact and the checks can be strict.
@ @dataclass(frozen=True)
# The moves
A random program is a list of steps: start a call, cancel one, control a key, or let time pass.
@ runs = st.builds
# How to invent steps
A "strategy" tells Hypothesis how to make random values.
@ configs =
# How to invent settings
Small numbers on purpose. Limits are reached more often, so bugs show up sooner.
@ class LimitedDetector
# A pretend server
A result that is a tuple plays the role of a 429.
@ async def run_program
# Set up one program
A pacer, and listeners that watch for broken promises.
> violations: list[str] :: The pacer catches errors inside listeners. A failed check there would vanish, so problems are collected and checked at the end.
@ async def body
# The function inside each call
It writes down when it really ran, and counts how many run together.
@ for step in program
# Play the program
> No idle gap :: If calls wait although nothing blocks them, the window must be full.
learn: `match` compares a value with several shapes, here the kinds of steps.
@ await pacer.aclose
# Check the big promises
Every call ended, ran at most once, and got its own result.
@ for times in starts.values()
# Check the limit itself
Compare each start with the one `limit` places later. They must be at least one window apart. Then check that equal priorities kept their order.
@ @settings
# Run it 400 times
When a program fails, Hypothesis makes it as short as possible and shows it to you.
? Why are problems inside listeners collected in a list?
* The pacer catches errors from listeners
- Lists are faster
- pytest does not support listeners
because: The emitter protects the pacer from bad listeners, and so it would also hide a failed check.

=== pyproject.toml
title: The identity card
summary: Name, version, tools and their settings, all in one file.
@ [build-system]
# Who it is
> name = :: The name on PyPI. You still write `import pacekeeper`.
> version = :: The release tag must match this number.
> dependencies = [] :: Installing this package brings nothing else with it.
@ keywords
# How people find it
Shown on PyPI and used by its search.
@ [dependency-groups]
# Tools for us, not for users
`uv sync` installs these. Users never get them.
@ [tool.hatch.build.targets.wheel]
# What goes into the package
Only the library itself, plus the tests in the source archive.
@ [tool.pytest.ini_options]
# Settings for the test tools
> filterwarnings = ["error"] :: Any warning makes a test fail. Forgotten coroutines are found this way.
> fail_under = 95 :: A run with coverage fails below this.
@ [tool.mypy]
# Settings for the code checkers
> strict = true :: Every function needs types.
> select = :: The groups of rules that are on.

=== .github/workflows/ci.yml
title: The robot that checks every push
summary: GitHub runs this file for every push to `main` and every pull request.
@ name: CI
# When and with what rights
> workflow_call: :: The release file can use these checks too.
> contents: read :: It may read the code but change nothing.
@ jobs:
# All checks, on four Python versions
The same commands you can run yourself.
> --locked :: Uses exactly the tool versions in `uv.lock`.

=== .github/workflows/release.yml
title: From tag to PyPI
summary: Runs when a version tag such as `v0.1.0` is pushed. It tests, builds and publishes.
@ name: Release
# Test first
Uses the file you just read, so a release never skips a check.
@ build:
# Build and compare versions
Stops if the tag and `pyproject.toml` disagree. The finished package is saved for the next job.
@ publish:
# Publish
> id-token: write :: Lets PyPI verify that this really is our GitHub project. No password is stored.
> needs: build :: Only this last job gets that right.

=== .gitignore
title: What Git must not keep
summary: Folders that can be created again, and private files.
@ # environments
# The list
> .pypirc :: Can hold PyPI passwords, so it must never be committed.
