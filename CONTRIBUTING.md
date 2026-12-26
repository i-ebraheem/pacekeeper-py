# Contributing

You need [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff format .
uv run ruff check .
uv run mypy
uv run pytest --cov
```

The tests run on a virtual-time event loop (`tests/helpers.py`), so they check
exact start times without waiting. `tests/test_properties.py` runs random
programs against the guarantees in the README.

New to the project? Open `docs/onboarding/index.html` in a browser: it explains
the code line by line. When you change code it explains, update its notes in the
same change; see [docs/onboarding](docs/onboarding/README.md).

## Releasing

1. Set `version` in `pyproject.toml`, run `uv lock`, and add a `CHANGELOG.md` entry.
2. Commit and push to `main`, and wait for CI.
3. Tag and push: `git tag v0.1.0 && git push origin v0.1.0`.

`release.yml` checks the tag, runs the tests, builds, and publishes to PyPI
with trusted publishing. No token is stored anywhere. A version can never be
uploaded twice, even after deleting it.
