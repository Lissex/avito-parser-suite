# Contributing

1. Create a virtual environment and install `.[dev]`.
2. Keep network behavior deterministic in tests by mocking HTTP calls.
3. Add a regression test for every parser or filtering fix.
4. Never add live cookies, proxy endpoints or captured personal data to fixtures.
5. Run `python -m compileall -q src` and `pytest` before opening a pull request.
