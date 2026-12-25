# Architecture

PESUAuth is a small, stateless FastAPI service. It has no database. Between requests it keeps only in-memory
[metrics](metrics.md), the rate limits' counts and the circuit breakers' states. PESU Academy is its only dependency.

## Layout

| Path                | What it holds                                                                                          |
| ------------------- | ------------------------------------------------------------------------------------------------------ |
| `app/app.py`        | The FastAPI app: routes, middleware and exception handlers                                             |
| `app/cli.py`        | The command line that runs it: `--host`, `--port`, `--debug`, the logging setup and uvicorn            |
| `app/openapi.py`    | The OpenAPI schema: FastAPI's, without the 422s this API never sends, and with the examples as written |
| `app/pesu.py`       | `PESUAcademy`: the login and profile calls to PESU Academy, and building profiles                      |
| `app/resilience.py` | The circuit breaker and the bulkhead in front of PESU Academy                                          |
| `app/ratelimit.py`  | The rate limits on `/authenticate`, their settings, and finding the client's IP address                |
| `app/models/`       | Request, response, profile and metrics models, and the upstream response models                        |
| `app/exceptions/`   | `PESUAcademyError` and its subclasses, one per failure the API reports                                 |
| `app/metrics/`      | The metrics collector, its middleware, the Prometheus renderer and token check                         |
| `app/docs/`         | The OpenAPI request and response examples for each route                                               |
| `app/templates/`    | `playground.html`, the API Explorer served at `/`                                                      |
| `app/request_id.py` | Request ID validation, UUIDv4 fallback, `request_id_var`, `RequestIdFilter`, and request ID middleware |
| `openapi.json`      | A generated copy of the schema (see [development.md](development.md#updating-openapijson))             |
| `clients/`          | The client libraries (see [development.md](development.md#client-libraries))                           |
| `scripts/`          | The test runner, the coding agent generator, the OpenAPI schema export and the benchmarks              |
| `tests/`            | Unit, functional and integration tests (see [testing.md](testing.md))                                  |

## How a request is handled

A call to `/authenticate` goes through these steps:

1. The request ID middleware runs first and looks for a valid Render `Rndr-Id`, then a valid caller `X-Request-ID`.
   If it finds neither, it generates a UUIDv4 hex ID. It binds the result for application logs and returns it in
   `X-Request-ID`. Outside a request, application logs use `-`.
1. The metrics middleware counts the request and starts timing it.
1. FastAPI validates the body against `RequestModel`. A body that fails is answered with a `400`.
1. The route checks the [rate limits](#rate-limits): the client's requests, then the username's failed logins. A
   request over either is a `429`.
1. The route calls `PESUAcademy.authenticate`. That is a `503` at once while the login's
   [circuit breaker](#calls-to-pesu-academy) is open, or, for a login that asks for the profile, while the profile
   call's breaker is open. Otherwise it takes one of the bulkhead's slots, or a `503` if none frees up within 5
   seconds. With a slot, it checks the breakers again, since a circuit may have opened while it waited.
1. It opens a new HTTP client for this request only.
1. It logs in to PESU Academy with the username and password. A rejected login is a `401`.
1. If a profile was asked for, it fetches it with the access token from the login, reads the fields it needs, and
   drops any fields that were not asked for.
1. The client is closed, and the slot given back, whether the request succeeded or not.
1. The route returns the result as a `ResponseModel`, and the security headers are added to the response.

Every failure is raised as an exception and turned into the same `{status, code, message, timestamp}` body by an
exception handler, so no route builds an error response itself.

## Errors

Each failure the API reports is a subclass of `PESUAcademyError`, which carries its status code, and the code and
fixed message the caller sees. Callers branch on the code, so one is never renamed or reused, only added; they are all
in `ErrorCode` in `app/exceptions/base.py`. The specifics, such as the username or what PESU Academy answered, go in
`detail`, which only the log sees.

| Exception                   | Status  | Code                       | When                                                              |
| --------------------------- | ------- | -------------------------- | ----------------------------------------------------------------- |
| `RequestValidationError`    | `400`   | `VALIDATION_ERROR`         | The request body or query failed validation (raised by FastAPI)   |
| `RequestBodyParseError`     | `400`   | `REQUEST_BODY_PARSE_ERROR` | The body could not be read at all, such as JSON that is not UTF-8 |
| `AuthenticationError`       | `401`   | `INVALID_CREDENTIALS`      | PESU Academy rejected the credentials                             |
| `MetricsAuthorizationError` | `401`   | `METRICS_TOKEN_INVALID`    | `METRICS_TOKEN` is set and the request did not carry it           |
| `RouteNotFoundError`        | `404`   | `ROUTE_NOT_FOUND`          | No route serves the path                                          |
| `MethodNotAllowedError`     | `405`   | `METHOD_NOT_ALLOWED`       | The path is not served for the method                             |
| `ProfileParseError`         | `422`   | `PROFILE_PARSE_ERROR`      | The profile response could not be parsed, so PESU's API changed   |
| `RateLimitError`            | `429`   | `RATE_LIMITED`             | The client or the username is over its rate limit                 |
| `UpstreamError`             | `502`   | `UPSTREAM_ERROR`           | The login failed: PESU Academy was unreachable or answered oddly  |
| `ProfileFetchError`         | `502`   | `PROFILE_FETCH_ERROR`      | The profile fetch failed, or PESU Academy declined to serve it    |
| `UpstreamUnavailableError`  | `503`   | `UPSTREAM_UNAVAILABLE`     | The login's circuit breaker is open, or its trial is running      |
| `ProfileUnavailableError`   | `503`   | `PROFILE_UNAVAILABLE`      | The profile call's breaker is open, or its trial is running       |
| `ServerBusyError`           | `503`   | `SERVER_BUSY`              | No slot in the bulkhead freed up in time                          |
| any other `HTTPException`   | its own | `HTTP_ERROR`               | Any other error the framework raises itself; none is today        |
| anything else               | `500`   | `INTERNAL_ERROR`           | An unexpected failure, rendered by the catch-all handler          |

## Calls to PESU Academy

- **Two calls at most:** a login, and a profile fetch only when the profile is asked for.
- **One client per request:** each request gets its own HTTP client, so no session state can pass from one user's
  login to another's. It is closed on every path, including errors and cancelled requests.
- **A 10-second timeout** on each call. A timeout or a connection failure is a `502`.
- **Redirects are not followed:** PESU Academy answers these calls directly, so a redirect means something changed, and
  it is reported as a `502`.
- **Values are returned as PESU Academy sends them:** a field it leaves out or sends in an unexpected shape becomes
  `null`, and is counted in `profile_parse_errors_total`.
- **At most 20 logins at a time:** a bulkhead caps the logins talking to PESU Academy at once. A login that finds every
  slot taken waits up to 5 seconds for one, longer than a typical login, then gets a `503` with `Retry-After: 5`.
- **A circuit breaker per call:** the login and the profile call each have one, with a count of its own. After 5 of
  its calls in a row fail, that call is not made for 30 seconds, and each login that needs it gets a `503` at once,
  with `Retry-After` set to the seconds left. Then the next login that needs it is let through as a trial, and the
  others get a `503` while it runs: its success closes the circuit, its failure opens it for another 30 seconds. The
  trial is the only probe; nothing calls PESU Academy in the background. A failed call is a timeout, a connection
  failure or a `5xx`. A `401`, any other response, and a cancelled call are not. `upstream_circuit_state{operation}`
  reports each state.
  - While the login's circuit is open, every login gets an `UpstreamUnavailableError`.
  - While the profile call's circuit is open, a login that asks for the profile gets a `ProfileUnavailableError`
    before its login is made: the request would fail without the profile anyway, so the login would be a wasted call
    to PESU Academy. A login without the profile is let through: it does not make the profile call, so that breaker is
    not asked, and failing profile calls never count against the login.
  - While both are open, the login's breaker answers, since it is asked first.

The breakers and the bulkhead live in this process's memory, which suits a service that runs as one process. Their
defaults are constants in `app/resilience.py`.

## Rate limits

`/authenticate` has two limits, checked in this order before anything is sent to PESU Academy. Both answer a `429`
with `Retry-After` set to the seconds until the request would be let through.

- **Per client IP address:** 20 requests in any 60 seconds by default. Every request counts once it is valid, whatever
  its outcome; a `400` does not count.
- **Per username, failed logins only:** 5 `401`s in any 15 minutes by default. While a username is over its limit,
  every login for it is turned away, the right password included, so the limit stops guessing rather than slowing it
  down. A successful login clears the count. Usernames are compared without regard to case, and the forms of one
  account (SRN, PRN, email, phone) are separate usernames. Logins still waiting on PESU Academy count too, so a burst of
  concurrent guesses cannot all get through, and no more than 5 logins for one username run at once.

The counts are kept in memory only, and lost when the process restarts. A key stops counting once its last hit is a
window old, and is dropped the next time its limiter counts a hit. Each limiter remembers at most 10,000 IP addresses or
usernames at a time; past that, the one quiet longest is forgotten. The limits and windows are set with the
`PESU_AUTH_*` variables in [development.md](development.md#configuration).

### Finding the client's address

In the hosted environments every request reaches the app from the hosting platform's proxy, so the peer address is the
same for every client. The real one is in `X-Forwarded-For`, which each proxy on the way appends the address it was
connected from to. Anything to the left of what the proxies appended came from the client and can be forged, so
`client_ip` counts from the right: with `PESU_AUTH_TRUSTED_PROXIES` set to N, the client is the Nth entry from the
right.

In the hosted environments that is the 3rd: `X-Forwarded-For` arrives as the client's address, a Cloudflare edge's, then
a private address of the hosting platform's that is also the peer, after whatever the client sent (checked in
pesu-dev/auth#272). If there are fewer entries than N, or that entry is not an IP address, the request falls back to the
peer address, sharing one limit with every such request. IPv6 clients are limited by their `/64`, since one host usually
has a whole `/64` to pick addresses from.

The app refuses to start with `PESU_AUTH_ENVIRONMENT` set to `staging` or `production` and `PESU_AUTH_TRUSTED_PROXIES`
unset, since every client would then share one limit.

## Privacy

Passwords and the access token PESU Academy issues are never logged, stored or returned. Validation errors are logged
without the submitted values, because they can include the whole request body. The username and the returned profile
are logged at `INFO`, to trace requests.

The client's IP address is used only as a rate-limit key, held in memory as described in [Rate limits](#rate-limits). It
is never logged, returned or used as a metric label; a request turned away by a limit is logged with its username only.
