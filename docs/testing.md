# Testing

We use `pytest`, and a pre-commit hook ensures tests are run automatically before every commit.

## Test layout

| Directory            | What it tests                                                          | Needs PESU Academy |
| -------------------- | ---------------------------------------------------------------------- | ------------------ |
| `tests/unit/`        | Everything, offline, with PESU Academy mocked. One file per concern    | No                 |
| `tests/functional/`  | `PESUAcademy` on its own, against the real PESU Academy                | Yes                |
| `tests/integration/` | The whole app through `TestClient`, with its real startup and shutdown | Yes                |

They always run in that order, unit first. `tests/unit/test_openapi_contract.py` uses Schemathesis to send generated
requests, valid and invalid, to the app and checks that every response matches the OpenAPI schema; it runs offline
like the rest of `tests/unit/`.

`METRICS_TOKEN` is turned off for every test, so a token in your shell or `.env` does not break the `/metrics` tests.
The tests that need a token set it themselves. The rate limits are turned off the same way (see
[Writing tests](#writing-tests)), but their settings are still read when the app is imported, so a bad value for one of
the `PESU_AUTH_*` variables in your shell or `.env` stops every test with an error naming it.

To run tests manually:

```bash
uv run pytest
```

To run one directory or file, which is the quickest way to iterate:

```bash
uv run pytest tests/unit -q
uv run pytest tests/unit/test_pesu.py -q
```

To check coverage:

```bash
uv run pytest --cov
```

Coverage is measured over every Python file outside `tests/` (`app/`, `scripts/` and
`.github/scripts/`), counting branches as well as lines, and the gate is **100%**. It is configured
once, under `[tool.coverage]` in `pyproject.toml`, so the command above, the pre-commit hook and CI
all enforce the same thing. Only the `if __name__ == "__main__":` line of a script is excluded; keep
its logic in a function that a test can call. The client libraries in `clients/` have tests and a gate of
their own (see [development.md](development.md#client-libraries)).

> [!NOTE]
> The pre-commit hook runs `python scripts/run_tests.py`, which uses the same underlying `pytest` runner.

## Tests that need credentials

The tests marked `secret_required` log in to PESU Academy for real. They need the
`TEST_*` variables in your `.env`. If any of `TEST_EMAIL`, `TEST_PRN`, `TEST_SRN`, `TEST_MOBILE` or `TEST_PASSWORD` is
missing, `scripts/run_tests.py` deselects those tests, warns that it has done so, and still enforces the coverage gate
on the rest.

The live tests all sign in to the same PESU Academy account. PESU Academy accepts more than one session for an
account at a time, so a run does not fail because another is in flight, but every run makes real logins to PESU
Academy: run them when you need them, not in a loop.

The live tests compare the profile PESU Academy returns with the `TEST_*` values field by field, so a
failure there after a PESU Academy release usually means their API changed rather than our code.
The tests that are not marked `secret_required` still call PESU Academy (with invalid credentials), so
only `tests/unit/` runs offline.

The live tests that call `PESUAcademy` log in through the `live_authenticate` fixture in `tests/conftest.py`: for
example, `await live_authenticate("TEST_EMAIL", profile=True)` logs in as `TEST_EMAIL` with `TEST_PASSWORD` and returns
the service's result. They never read a credential themselves, because pytest prints the arguments of the function a
failure is raised in (every function's with `--tb=long`). A test that called `authenticate(username, password)` and
failed inside the service would print the password, or the access token PESU had just issued. GitHub hides a secret in
CI's logs only when it is printed exactly as stored, and the token is no secret at all. The fixture reads the variables
itself, and if the service raises, it fails naming only the error's class, with none of the service's functions in the
traceback. The shape test below logs in the same way. `tests/unit/test_live_authenticate.py` checks that a failing
login shows neither a marker password nor a marker token, and fails if a file in `tests/functional/` reads an
environment variable. The integration tests send the credentials through `TestClient`, which turns any error in the app
into a response, so none of the app's functions are in their tracebacks either. `--showlocals` would still print each
test's own variables, the integration tests' request bodies included: never run the live tests with it.

The unit tests serve PESU Academy's responses from the fixture payloads in `tests/conftest.py`, which were written by
hand from the live API's key names and types, with invented values. `tests/functional/test_upstream_shape_functional.py`
keeps them honest: it logs in once through `PESUAcademy`, records PESU's login and profile responses in memory, and
compares their shape (every key path and the JSON type found there, never a value) with the payloads' shape (the
`check_upstream_shape` fixture in `tests/conftest.py`).

- **It fails** when a field the models in `app/models/upstream.py` read is missing from PESU's response, or has a
  different type than in the payloads. The fields are worked out from the models, so a field added to a model is checked
  without further changes. A field the test account has no value for (`null` or `""`) matches any type. It also fails if
  a response could not be read (the login was refused, or PESU answered with an error or not at all) or `PESUAcademy`
  raised; its message then says so, and does not ask for the payloads to change.
- **It reports**, without failing, every other difference: keys only in PESU's response, keys only in the payloads,
  and unread fields whose type differs. They are printed under the test, which `scripts/run_tests.py` and CI show
  (`-s`).
- **Its output is key paths, type names, statuses and error classes only.** A key that is not a plain name (letters,
  digits and underscores, without four digits in a row) could be data, such as a student's ID or name, and is printed as
  `<key>`. The credentials and the responses are never in a frame that pytest could print when the test fails, and
  nothing is saved to disk. `tests/unit/test_upstream_shape.py` runs the check against a fake PESU whose every value is
  a marker and checks that a failing run shows none of them.

When it says the payloads no longer match, PESU has changed its API: update the payloads in `tests/conftest.py` to the
new shape, and the model in `app/models/upstream.py` if the service must read the field differently. Copy key names and
types only; never put a real response, or any value from one, in the payloads.

In CI, pull requests come from branches of this repository, which receive the repository's secrets. So the *Test suite &
coverage* job of the *CI Checks* workflow runs the live tests on every pull request, again in the merge queue, and on
every push to `dev`. Dependabot's pull requests are the exception: GitHub gives the runs Dependabot triggers no
repository secrets. A run without the secrets runs the reduced suite and says so in the run's summary.

## Benchmarks

The scripts in `scripts/benchmark/` write their CSVs and plots to `benchmark/results/` at the
repository root, named `{script}_{date}_{time}.{ext}`, or `{script}_{date}_{time}_{tag}.{ext}` with `--tag`, which
labels an experimental run. Pass `--output-dir` to write elsewhere, or `--output` to name one file explicitly. All of it is
gitignored.

Each row of `benchmark_requests.py`'s CSV is one request: `status` (1 for a success), `time` (its latency in seconds)
and `start` (when it started, in seconds from the start of the run). Throughput comes from elapsed time, never from the
sum of the latencies, which overlap in a `--parallel` run: `benchmark_requests.py` times the whole run, and
`analyze_benchmark.py` measures from the first request's start to the last one's end. It still reads an older CSV
without `start`, and says when it has had to fall back to adding the latencies up, which is only right for a
sequential run.

```bash
cd scripts/benchmark
uv run --group benchmark python benchmark_requests.py --num-requests 100 --parallel --tag baseline
uv run --group benchmark python analyze_benchmark.py -f ../../benchmark/results/benchmark_requests_*.csv
```

`benchmark_requests.py` signs in with `TEST_PRN` and `TEST_PASSWORD` from your `.env`, so every request
is a real login to PESU Academy through the API you point it at. Keep `--num-requests` small, and do not
run it alongside the live tests: both wait on PESU Academy, so each skews the other's timings.

Every request comes from one address and signs in as one username, so the [rate limits](architecture.md#rate-limits)
would turn much of a run away with `429`s: past 20 requests a minute from the address, and past 5 logins in progress
at once for the username, since logins still in progress count towards its failed-login limit. Start a local server
with both off:

```bash
PESU_AUTH_IP_RATE_LIMIT=0 PESU_AUTH_USERNAME_FAILURE_LIMIT=0 uv run python -m app.app
```

The bulkhead stays on, so with `--max-workers` above 20, a login that finds every slot taken for 5 seconds gets a
`503`. A hosted environment keeps its limits: benchmark it with no more than 20 requests a minute and
`--max-workers 5` or fewer.

## Writing tests

- Write tests for all new features and bug fixes
- Place them in the `tests/` directory
- Name your test files and functions with the `test_` prefix (required by `pytest` and validated by pre-commit)
- Keep test cases small, meaningful, and well-named
- Never let a unit test reach PESU Academy. `tests/unit/conftest.py` has fixtures for this:
  `upstream` replaces the client's `post()`, and `wire` serves responses at the transport layer so a
  test can inspect the exact requests sent, through the whole app if needed
  (`tests/unit/test_authenticate_flow.py`)
- Put assertions about an exception after its `with pytest.raises(...)` block, not inside it, where
  they never run
- `mypy` checks the code in `tests/` too, without asking for annotations. Send a deliberately invalid value
  through a model's `model_validate({...})` rather than its constructor, whose arguments are typed; assert that an
  optional value, such as an error's `detail`, is not `None` before looking inside it; and `cast` a stand-in to
  the type it replaces, as `fake_request()` in `tests/unit/test_request_id.py` does
- Every test starts with the rate limits off, `PESU_AUTH_TRUSTED_PROXIES` at `0`, and new circuit breakers and a new
  bulkhead (`_fresh_limits` in `tests/conftest.py`), so one test's failed logins or upstream failures cannot affect
  the next. A test of the limits or the breakers sets up its own, as `tests/unit/test_authenticate_flow.py` does
