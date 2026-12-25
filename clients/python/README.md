# pesu-auth-client

A Python client for [pesu-auth](https://github.com/pesu-dev/auth), the API that signs in PES University students with
their PESU Academy credentials. It needs Python 3.11 or newer.

```python
from pesu_auth_client import InvalidCredentialsError, PesuAuth

with PesuAuth() as pesu:
    try:
        login = pesu.authenticate("PES1202000001", "mySecurePassword123", profile=True)
    except InvalidCredentialsError:
        print("Wrong username or password")
    else:
        print(login.profile.name, login.profile.campus_code)
```

With asyncio, use `AsyncPesuAuth`, which has the same methods:

```python
async with AsyncPesuAuth() as pesu:
    login = await pesu.authenticate(username, password, profile=True)
```

## Install

The package is not on PyPI, and is not attached to pesu-auth's releases yet. Until then, build it from a clone of
[pesu-dev/auth](https://github.com/pesu-dev/auth):

```bash
cd clients/python
uv run python generate.py
uv build --wheel        # writes dist/pesu_auth_client-0.0.0-py3-none-any.whl
```

## Signing in

`authenticate(username, password)` returns a `Login`. Its options are:

- `profile=True` also fetches the student's `Profile`, which takes longer. Its fields are the ones in
  [the API's `ProfileObject`](https://github.com/pesu-dev/auth#profileobject), in snake_case: `campusCode` is
  `campus_code`.
- `fields=["name", "prn"]` fetches only those profile fields. The others are `None`, as is a field PESU Academy has no
  value for.

`health()` says whether the service is running, and which version.

Create the client once and reuse it, because it keeps its connections open. `PesuAuth(timeout=60)` waits longer than the
default 30 seconds, and `PesuAuth("http://localhost:5000")` calls a pesu-auth you run yourself. Always use `https://` for
one on another machine, because every call carries a password.

## Errors

Every failure is a `PesuAuthError`, or one of these subclasses of it:

| Error                     | When                                                                            | What to do                                      |
| ------------------------- | ------------------------------------------------------------------------------- | ----------------------------------------------- |
| `InvalidCredentialsError` | The username or password is wrong                                               | Ask the student again                           |
| `InvalidRequestError`     | The request is not valid, such as an empty username                             | Fix what `message` names                        |
| `RateLimitedError`        | Too many requests, or too many failed logins for the username                   | Wait `retry_after` seconds                      |
| `UpstreamError`           | PESU Academy could not be reached, or answered in a way pesu-auth could not use | Try again later                                 |
| `UnavailableError`        | PESU Academy has been failing, or pesu-auth is busy                             | Wait `retry_after` seconds                      |
| `PesuAuthConnectionError` | pesu-auth did not answer: a network problem, a wrong address or a timeout       | Check the connection and address, and try again |

Each has:

- `message`, for people to read. It may be reworded, so do not compare it.
- `code`, the API's [stable code](https://github.com/pesu-dev/auth#errors), such as `PROFILE_UNAVAILABLE`, when you need
  to be more specific than the class. More codes may be added.
- `status`, `retry_after` and `request_id`. Quote the last one when reporting a problem.

Any of them except `message` is `None` when the answer did not include it.

The client never retries by itself: pesu-auth limits logins, and blocks a username for a while after several failed ones.

## Versions

The client has the version of the pesu-auth it was built from, and accepts fields and values that a newer pesu-auth adds.
