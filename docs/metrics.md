# Metrics

How `/metrics` collects its counters, what each one means, and how to protect and scrape the endpoint. The request
parameters and responses are in the [README](../README.md#metrics).

The counters for both hosted environments are charted on the public
[metrics dashboard](https://loyalplateau1250.grafana.net/public-dashboards/bd1df85e9420490f88978906b0d9fbdf).

## How collection works

Everything is counted **in this process, in memory**. There is no database and no external dependency, and the counters
**reset to zero when the process restarts**, which on the hosted environments is often. The process start time
(`startTimeSeconds` in JSON, `process_start_time_seconds` in Prometheus) is exposed so a dashboard can tell a restart
apart from a drop in traffic.

Collection happens at three layers, and which layer records what is deliberate:

| Layer                  | What it records                                                   | Why there                                                                                                                                                                                        |
| ---------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **HTTP middleware**    | request counts, status codes, matched route, latency, in-flight   | It is the only place that sees every request, including ones that never reach a route                                                                                                            |
| **Exception handlers** | the error's exception class, and which rate limit it was          | The middleware sees a status code; only the handler knows which class produced it. `UpstreamError` and `ProfileFetchError` are both `502`, and the class is the only thing that tells them apart |
| **`app/pesu.py`**      | upstream calls, client lifecycle, profile parsing, circuit states | These are not HTTP requests to this API at all, so nothing above could see them                                                                                                                  |

The middleware and the handlers write to **different metric families**, so a single failed request contributes exactly
one status sample and exactly one error sample, never two of either.

Two accounting rules hold at all times, and are the quickest way to tell whether the numbers are trustworthy:

```
requests.success + requests.failed + requestsInFlight  ==  requests.total
sum(responsesByStatus)                                 ==  requests.success + requests.failed
```

A login failure's *reason* comes from `errorsByType`, which names the exception class.
`authenticationResults` carries only the outcome, so the reason is recorded in exactly one place, and
`sum(authenticationResults) == authentication.total` modulo attempts still in flight. `authenticationLatency` times the
successful ones, so its two counts add up to `authenticationResults.success`.

Two breakdowns add up to a count elsewhere: `sum(rateLimited)` is `errorsByType.RateLimitError`, and for each upstream
operation `sum(errorsByReason)` is `error`.

`sum(errorsByType)` equals `requests.failed`, once no request is in flight: every failed response is rendered by an
exception handler of ours, so each is counted under its exception class. That includes a `404` for an unknown path
(`RouteNotFoundError`) and a `405` for an unsupported method (`MethodNotAllowedError`), which is where scanners
probing for other software show up.

A few definitions that are easy to assume wrongly:

- **Latency is time to response *start***, not full request duration. The middleware measures up to the point the
  response begins; the body streams afterwards. It uses a monotonic clock, so an NTP correction cannot corrupt the sum.
- **Success means a status below 400**, not below 300. `/readme` answers `308`, and that is the endpoint working.
- **Latencies are histograms.** Each has `_sum`, `_count` and cumulative `_bucket{le}` series: how many requests took at
  most `le` seconds. The bounds are the same for all of them (`LATENCY_BUCKETS` in `app/metrics/collector.py`) and are
  closest together from 0.2 to 1 second, where logins fall. See [Reading percentiles](#reading-percentiles).
- **Scrapes of `/metrics` count themselves.** Excluding them would break the accounting rules above; subtract
  `pesu_auth_route_requests_total{route="/metrics"}` if you need traffic without them.
- **A cancelled request is not recorded as an outcome.** If a caller disconnects, `requests.total` has already counted
  it but no status ever exists, so `total` legitimately exceeds `success + failed + inFlight` by the number abandoned.

## What each metric means

**Traffic**

| Metric                                | Meaning                                                                                                                                                                                                                                                                  |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `requests_total`                      | Requests received, counted on arrival                                                                                                                                                                                                                                    |
| `requests_success_total`              | Answered with a status below 400                                                                                                                                                                                                                                         |
| `requests_failed_total`               | Answered with a status of 400 or above                                                                                                                                                                                                                                   |
| `requests_in_flight`                  | Received but not yet answered. A gauge; it is what explains the gap in the totals                                                                                                                                                                                        |
| `responses_total{status}`             | Responses by HTTP status code                                                                                                                                                                                                                                            |
| `route_requests_total{method,route}`  | Requests by matched route template and method. Never a caller-supplied path: the docs pages and `/openapi.json` appear under their fixed paths, any other unmatched path becomes `<unmatched>` rather than a new series per probe, and an unknown verb becomes `<other>` |
| `request_latency_seconds`             | Time to response start, all routes                                                                                                                                                                                                                                       |
| `route_latency_seconds{method,route}` | The same, per route                                                                                                                                                                                                                                                      |

The Docker image's `HEALTHCHECK` requests `GET /health` from inside the container every 30 seconds (every second
while the container starts), and those requests are counted here like any other. A container started from the image
therefore shows a steady stream of `/health` requests even with no outside traffic.

**Failures**

| Metric                           | Meaning                                                                                                                                                                                                                                                                                                                                                                                                     |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `failures_total{fault}`          | Failed requests by whose fault it was: `client` for 4xx, `server` for 5xx. Alert on `server` without enumerating status codes                                                                                                                                                                                                                                                                               |
| `errors_total{type}`             | Errors rendered by an exception handler, by exception class: `AuthenticationError`, `UpstreamError`, `ProfileFetchError`, `ProfileParseError`, `RateLimitError`, `UpstreamUnavailableError`, `ProfileUnavailableError`, `ServerBusyError`, `MetricsAuthorizationError`, `RequestBodyParseError`, `RequestValidationError`, `RouteNotFoundError`, `MethodNotAllowedError`, or whatever reached the catch-all |
| `rate_limited_total{limit}`      | Requests a rate limit turned away, by which one: `ip` (too many requests from one client IP address, which a campus network or another app's server can share), `failed_logins` (too many wrong passwords for one username) or `logins_in_progress` (too many logins for one username at once). The caller gets the same `429` for all three                                                                |
| `validation_errors_total{field}` | Request validation failures by the field that failed. Unrecognised keys collapse into `other`, since the request body is caller-controlled                                                                                                                                                                                                                                                                  |

**Authentication**

| Metric                                    | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `authentication_requests_total{profile}`  | Authentication requests, split by whether profile data was asked for                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `authentication_results_total{result}`    | Attempts by outcome: `success` or `failure`. Deliberately only those two; `errors_total` already names the exception class, and recording the reason here too would put one fact in two places. This family exists for the login **success rate**, where success and failure share a denominator                                                                                                                                                                                                                                                                                                                                                                                        |
| `authentication_latency_seconds{profile}` | How long successful logins took, split by whether profile data was asked for, including any wait for a free slot. Use this for "how long does signing in take": `route_latency_seconds` for `/authenticate` mixes both kinds of login with instant `400`s and `429`s and with timeouts                                                                                                                                                                                                                                                                                                                                                                                                  |
| `profile_field_filtering_total{enabled}`  | Profile fetches, split by whether the caller narrowed the returned fields. Recorded where the branch is taken, so a caller passing exactly the default list, in any order, counts as `false`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `profile_parse_errors_total{reason}`      | Profile response problems by what broke: `response_structure` (the response could not be parsed, a `422`), `unknown_campus_code` (a campus name with no known campus code), `missing_field` (a field PESU Academy did not send at all) and `unexpected_value` (a field sent in an unexpected shape). The last two are counted once per field, returned to the caller as `null`, and named in the log. `response_structure`, `missing_field` and `unexpected_value` mean PESU Academy's API changed; `unknown_campus_code` usually means a new campus, or a new way of writing a campus's name. A field PESU Academy sends with no value is not counted: that is a student with no value |

**Upstream (PESU Academy)**

PESU Academy is the only dependency this service has, and the only thing that can be slow or down. Its latency is
measured separately from the API's own, so a slow request can be attributed rather than guessed at. Two operations,
both calls to PESU Academy: `login`, and `profile_fetch` (made only when a profile is requested).

| Metric                                       | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| -------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `upstream_requests_total{operation,outcome}` | Calls by outcome: `success`, `error` (raised, including timeouts), `cancelled` (we walked away: a disconnect or a shutdown, deliberately *not* counted as an error)                                                                                                                                                                                                                                                                      |
| `upstream_responses_total{operation,status}` | The status code PESU Academy returned                                                                                                                                                                                                                                                                                                                                                                                                    |
| `upstream_errors_total{operation,reason}`    | Why calls ended with the outcome `error`: `connect_timeout`, `response_timeout` (connected, but no whole answer in time), `connection_failed` (refused, or DNS or TLS failed), `connection_lost` (dropped before the whole answer arrived, or the answer was not HTTP) or `other` (an answer that could not be decoded, or a fault of our own; the log says which). A `5xx` is an answer, so it is in `upstream_responses_total` instead |
| `upstream_latency_seconds{operation}`        | Seconds spent waiting on each operation                                                                                                                                                                                                                                                                                                                                                                                                  |
| `upstream_circuit_state{operation}`          | The circuit breaker in front of each call, with a count of its own: `0` closed, `1` half-open (one trial request let through), `2` open (no calls made). A gauge, `0` for both operations from the start. It changes only when a request arrives, so after the 30-second cool-down it still reads `2` until the next request becomes the trial                                                                                           |
| `upstream_circuit_opened_total{operation}`   | How many times that breaker has opened, a failed trial included. Above `0`, PESU Academy was failing at some point since the process started, even if the state is `0` again                                                                                                                                                                                                                                                             |

A wrong password counts as a **successful** `login` call: PESU answered, with a `401`. The call worked; the
credentials did not. Likewise a profile response we cannot parse is a successful `profile_fetch`; the fetch worked and
our parsing of it did not.

The circuit breakers count failures differently: a timeout or a connection failure (an `error` outcome) and a `5xx`
response (a `success` outcome, since PESU answered) both count towards opening the breaker of that operation, and a
`401` or any other response does not. A failing `profile_fetch` never counts against `login`, nor a successful `login`
for `profile_fetch`.

A request turned away by a rate limit (`429`), an open circuit or a full bulkhead (`503`) makes no call to PESU Academy,
so it is in none of these. It is counted in `errors_total` under `RateLimitError`, `UpstreamUnavailableError` (the
`login` circuit), `ProfileUnavailableError` (the `profile_fetch` circuit, which turns away only logins that ask for the
profile) or `ServerBusyError`, and in `authentication_results_total` as a `failure`. `rate_limited_total` says which of the
rate limits it was. The client's IP address and the username are never used as labels.

**Internals**

| Metric                            | Meaning                                                                                                                                                                                                     |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `http_clients_total{event}`       | `created`, `closed`, `close_failed`. **`created` minus `closed` is how many are still open**, which should be `0` at rest; each login closes its own client. A number that climbs is a connection-pool leak |
| `lifespan_events_total{event}`    | `startup` and `shutdown` seen by this process                                                                                                                                                               |
| `process_start_time_seconds`      | Start time since the Unix epoch. A gauge, so restarts are visible                                                                                                                                           |
| `build_info{version,environment}` | Always `1`. Its labels are the running version and environment, so that a saved read says which release its counters are from                                                                               |

## Reading percentiles

The average hides slow logins: ninety of 0.35 s and ten of 4 s average 0.7 s. The percentiles don't. For how long signing
in takes, read `authenticationLatency` (`authentication_latency_seconds`); for how much of it is PESU Academy, read
`upstream`.

**From one read**, use the JSON view. Its `p50Seconds`, `p95Seconds` and `p99Seconds` cover everything since the process
started (`startTimeSeconds`):

```bash
curl -s -H "Authorization: Bearer <token>" "http://localhost:5000/metrics?fmt=json" |
  jq '.authenticationLatency | map_values(del(.buckets))'
```

**Between two reads**, subtract the buckets. The percentiles themselves cannot be subtracted. This works only if the
process did not restart in between, which `startTimeSeconds` tells:

```bash
jq -n --slurpfile before before.json --slurpfile after after.json '
  if $before[0].startTimeSeconds != $after[0].startTimeSeconds then error("the process restarted between the reads")
  else
    $before[0].authenticationLatency["false"].buckets as $earlier
    | $after[0].authenticationLatency["false"].buckets
    | with_entries(.value -= $earlier[.key])
    | . as $buckets
    | def at_most($q): first($buckets | to_entries[] | select(.value >= $q * $buckets["+Inf"]) | .key);
      {logins: .["+Inf"], p50AtMost: at_most(0.5), p95AtMost: at_most(0.95), p99AtMost: at_most(0.99)}
  end'
```

It prints the upper bound of the bucket each percentile is in, for logins without the profile. Use `["true"]` for the ones
with it.

**With a scraper**, let Prometheus do both, restarts included:

```
histogram_quantile(0.95, sum by (le, profile) (rate(pesu_auth_authentication_latency_seconds_bucket[1h])))
```

What to keep in mind:

- **They are estimates.** Only the bucket is known, and a percentile is placed inside it as if the requests were spread
  evenly. It is off by at most the width of that bucket: 0.1 s for a typical login, more for a slow one. Anything above
  20 s reads as 20.
- **A few requests make no percentile.** Below a hundred logins or so, the 99th percentile is just the slowest one.
- **Our monitors sign in too**, and are counted like anyone else.

## Prometheus response

The example leaves out the `_bucket` lines of all but one series of each histogram. A real response has them for every
series.

<details>
<summary>Full example (<code>fmt=prometheus</code>)</summary>

```
# HELP pesu_auth_requests_total HTTP requests received.
# TYPE pesu_auth_requests_total counter
pesu_auth_requests_total 1284
# HELP pesu_auth_requests_success_total HTTP requests answered with a status below 400.
# TYPE pesu_auth_requests_success_total counter
pesu_auth_requests_success_total 1102
# HELP pesu_auth_requests_failed_total HTTP requests answered with a status of 400 or above.
# TYPE pesu_auth_requests_failed_total counter
pesu_auth_requests_failed_total 181
# HELP pesu_auth_responses_total HTTP responses, by status code.
# TYPE pesu_auth_responses_total counter
pesu_auth_responses_total{status="200"} 1094
pesu_auth_responses_total{status="308"} 8
pesu_auth_responses_total{status="400"} 12
pesu_auth_responses_total{status="401"} 157
pesu_auth_responses_total{status="429"} 3
pesu_auth_responses_total{status="500"} 4
pesu_auth_responses_total{status="502"} 5
# HELP pesu_auth_route_requests_total HTTP requests, by matched route and method.
# TYPE pesu_auth_route_requests_total counter
pesu_auth_route_requests_total{method="GET",route="/"} 8
pesu_auth_route_requests_total{method="GET",route="/health"} 302
pesu_auth_route_requests_total{method="GET",route="/metrics"} 180
pesu_auth_route_requests_total{method="GET",route="/readme"} 8
pesu_auth_route_requests_total{method="POST",route="/authenticate"} 786
# HELP pesu_auth_errors_total Errors rendered by an exception handler, by exception class.
# TYPE pesu_auth_errors_total counter
pesu_auth_errors_total{type="AuthenticationError"} 157
pesu_auth_errors_total{type="ProfileFetchError"} 3
pesu_auth_errors_total{type="RateLimitError"} 3
pesu_auth_errors_total{type="RequestValidationError"} 12
pesu_auth_errors_total{type="RuntimeError"} 4
pesu_auth_errors_total{type="UpstreamError"} 2
# HELP pesu_auth_authentication_requests_total Authentication requests, by whether profile data was requested.
# TYPE pesu_auth_authentication_requests_total counter
pesu_auth_authentication_requests_total{profile="false"} 640
pesu_auth_authentication_requests_total{profile="true"} 134
# HELP pesu_auth_authentication_results_total Authentication attempts, by outcome. errors_total says why one failed.
# TYPE pesu_auth_authentication_results_total counter
pesu_auth_authentication_results_total{result="failure"} 169
pesu_auth_authentication_results_total{result="success"} 604
# HELP pesu_auth_authentication_latency_seconds Seconds a successful login took, by whether it asked for the profile.
# TYPE pesu_auth_authentication_latency_seconds histogram
pesu_auth_authentication_latency_seconds_bucket{le="0.005",profile="false"} 0
pesu_auth_authentication_latency_seconds_bucket{le="0.025",profile="false"} 0
pesu_auth_authentication_latency_seconds_bucket{le="0.1",profile="false"} 0
pesu_auth_authentication_latency_seconds_bucket{le="0.2",profile="false"} 0
pesu_auth_authentication_latency_seconds_bucket{le="0.3",profile="false"} 7
pesu_auth_authentication_latency_seconds_bucket{le="0.4",profile="false"} 78
pesu_auth_authentication_latency_seconds_bucket{le="0.5",profile="false"} 237
pesu_auth_authentication_latency_seconds_bucket{le="0.6",profile="false"} 368
pesu_auth_authentication_latency_seconds_bucket{le="0.8",profile="false"} 443
pesu_auth_authentication_latency_seconds_bucket{le="1",profile="false"} 464
pesu_auth_authentication_latency_seconds_bucket{le="1.5",profile="false"} 472
pesu_auth_authentication_latency_seconds_bucket{le="2.5",profile="false"} 474
pesu_auth_authentication_latency_seconds_bucket{le="5",profile="false"} 474
pesu_auth_authentication_latency_seconds_bucket{le="10",profile="false"} 474
pesu_auth_authentication_latency_seconds_bucket{le="20",profile="false"} 474
pesu_auth_authentication_latency_seconds_bucket{le="+Inf",profile="false"} 474
pesu_auth_authentication_latency_seconds_sum{profile="false"} 257
pesu_auth_authentication_latency_seconds_count{profile="false"} 474
pesu_auth_authentication_latency_seconds_sum{profile="true"} 108.2
pesu_auth_authentication_latency_seconds_count{profile="true"} 130
# HELP pesu_auth_profile_field_filtering_total Profile fetches, by whether the caller narrowed the fields returned.
# TYPE pesu_auth_profile_field_filtering_total counter
pesu_auth_profile_field_filtering_total{enabled="false"} 90
pesu_auth_profile_field_filtering_total{enabled="true"} 40
# HELP pesu_auth_profile_parse_errors_total Profile problems, keyed by what was missing, unreadable or unmapped.
# TYPE pesu_auth_profile_parse_errors_total counter
pesu_auth_profile_parse_errors_total{reason="unknown_campus_code"} 3
# HELP pesu_auth_rate_limited_total Requests a rate limit turned away, by which limit.
# TYPE pesu_auth_rate_limited_total counter
pesu_auth_rate_limited_total{limit="failed_logins"} 1
pesu_auth_rate_limited_total{limit="ip"} 2
# HELP pesu_auth_validation_errors_total Request validation failures, by the field that failed.
# TYPE pesu_auth_validation_errors_total counter
pesu_auth_validation_errors_total{field="password"} 4
pesu_auth_validation_errors_total{field="username"} 8
# HELP pesu_auth_failures_total Failed requests, by whose fault it was: the caller's (4xx) or ours (5xx).
# TYPE pesu_auth_failures_total counter
pesu_auth_failures_total{fault="client"} 172
pesu_auth_failures_total{fault="server"} 9
# HELP pesu_auth_request_latency_seconds Seconds from receiving a request to starting its response.
# TYPE pesu_auth_request_latency_seconds histogram
pesu_auth_request_latency_seconds_bucket{le="0.005"} 508
pesu_auth_request_latency_seconds_bucket{le="0.025"} 513
pesu_auth_request_latency_seconds_bucket{le="0.1"} 513
pesu_auth_request_latency_seconds_bucket{le="0.2"} 513
pesu_auth_request_latency_seconds_bucket{le="0.3"} 523
pesu_auth_request_latency_seconds_bucket{le="0.4"} 631
pesu_auth_request_latency_seconds_bucket{le="0.5"} 850
pesu_auth_request_latency_seconds_bucket{le="0.6"} 1041
pesu_auth_request_latency_seconds_bucket{le="0.8"} 1181
pesu_auth_request_latency_seconds_bucket{le="1"} 1246
pesu_auth_request_latency_seconds_bucket{le="1.5"} 1273
pesu_auth_request_latency_seconds_bucket{le="2.5"} 1280
pesu_auth_request_latency_seconds_bucket{le="5"} 1280
pesu_auth_request_latency_seconds_bucket{le="10"} 1280
pesu_auth_request_latency_seconds_bucket{le="20"} 1283
pesu_auth_request_latency_seconds_bucket{le="+Inf"} 1283
pesu_auth_request_latency_seconds_sum 481.461
pesu_auth_request_latency_seconds_count 1283
# HELP pesu_auth_route_latency_seconds Seconds from receiving a request to starting its response, by route.
# TYPE pesu_auth_route_latency_seconds histogram
pesu_auth_route_latency_seconds_sum{method="GET",route="/"} 0.08
pesu_auth_route_latency_seconds_count{method="GET",route="/"} 8
pesu_auth_route_latency_seconds_sum{method="GET",route="/health"} 0.413
pesu_auth_route_latency_seconds_count{method="GET",route="/health"} 302
pesu_auth_route_latency_seconds_sum{method="GET",route="/metrics"} 0.36
pesu_auth_route_latency_seconds_count{method="GET",route="/metrics"} 180
pesu_auth_route_latency_seconds_sum{method="GET",route="/readme"} 0.008
pesu_auth_route_latency_seconds_count{method="GET",route="/readme"} 8
pesu_auth_route_latency_seconds_bucket{le="0.005",method="POST",route="/authenticate"} 15
pesu_auth_route_latency_seconds_bucket{le="0.025",method="POST",route="/authenticate"} 15
pesu_auth_route_latency_seconds_bucket{le="0.1",method="POST",route="/authenticate"} 15
pesu_auth_route_latency_seconds_bucket{le="0.2",method="POST",route="/authenticate"} 15
pesu_auth_route_latency_seconds_bucket{le="0.3",method="POST",route="/authenticate"} 25
pesu_auth_route_latency_seconds_bucket{le="0.4",method="POST",route="/authenticate"} 133
pesu_auth_route_latency_seconds_bucket{le="0.5",method="POST",route="/authenticate"} 352
pesu_auth_route_latency_seconds_bucket{le="0.6",method="POST",route="/authenticate"} 543
pesu_auth_route_latency_seconds_bucket{le="0.8",method="POST",route="/authenticate"} 683
pesu_auth_route_latency_seconds_bucket{le="1",method="POST",route="/authenticate"} 748
pesu_auth_route_latency_seconds_bucket{le="1.5",method="POST",route="/authenticate"} 775
pesu_auth_route_latency_seconds_bucket{le="2.5",method="POST",route="/authenticate"} 782
pesu_auth_route_latency_seconds_bucket{le="5",method="POST",route="/authenticate"} 782
pesu_auth_route_latency_seconds_bucket{le="10",method="POST",route="/authenticate"} 782
pesu_auth_route_latency_seconds_bucket{le="20",method="POST",route="/authenticate"} 785
pesu_auth_route_latency_seconds_bucket{le="+Inf",method="POST",route="/authenticate"} 785
pesu_auth_route_latency_seconds_sum{method="POST",route="/authenticate"} 480.6
pesu_auth_route_latency_seconds_count{method="POST",route="/authenticate"} 785
# HELP pesu_auth_upstream_requests_total Requests made to PESU Academy, by operation and outcome.
# TYPE pesu_auth_upstream_requests_total counter
pesu_auth_upstream_requests_total{operation="login",outcome="error"} 2
pesu_auth_upstream_requests_total{operation="login",outcome="success"} 768
pesu_auth_upstream_requests_total{operation="profile_fetch",outcome="error"} 1
pesu_auth_upstream_requests_total{operation="profile_fetch",outcome="success"} 132
# HELP pesu_auth_upstream_responses_total Responses from PESU Academy, by operation and status code.
# TYPE pesu_auth_upstream_responses_total counter
pesu_auth_upstream_responses_total{operation="login",status="200"} 611
pesu_auth_upstream_responses_total{operation="login",status="401"} 157
pesu_auth_upstream_responses_total{operation="profile_fetch",status="200"} 130
pesu_auth_upstream_responses_total{operation="profile_fetch",status="502"} 2
# HELP pesu_auth_upstream_errors_total Requests to PESU Academy that ended in an error, by operation and why.
# TYPE pesu_auth_upstream_errors_total counter
pesu_auth_upstream_errors_total{operation="login",reason="response_timeout"} 2
pesu_auth_upstream_errors_total{operation="profile_fetch",reason="response_timeout"} 1
# HELP pesu_auth_upstream_latency_seconds Seconds spent waiting on PESU Academy, by operation.
# TYPE pesu_auth_upstream_latency_seconds histogram
pesu_auth_upstream_latency_seconds_bucket{le="0.005",operation="login"} 0
pesu_auth_upstream_latency_seconds_bucket{le="0.025",operation="login"} 0
pesu_auth_upstream_latency_seconds_bucket{le="0.1",operation="login"} 0
pesu_auth_upstream_latency_seconds_bucket{le="0.2",operation="login"} 0
pesu_auth_upstream_latency_seconds_bucket{le="0.3",operation="login"} 12
pesu_auth_upstream_latency_seconds_bucket{le="0.4",operation="login"} 129
pesu_auth_upstream_latency_seconds_bucket{le="0.5",operation="login"} 390
pesu_auth_upstream_latency_seconds_bucket{le="0.6",operation="login"} 603
pesu_auth_upstream_latency_seconds_bucket{le="0.8",operation="login"} 721
pesu_auth_upstream_latency_seconds_bucket{le="1",operation="login"} 752
pesu_auth_upstream_latency_seconds_bucket{le="1.5",operation="login"} 764
pesu_auth_upstream_latency_seconds_bucket{le="2.5",operation="login"} 768
pesu_auth_upstream_latency_seconds_bucket{le="5",operation="login"} 768
pesu_auth_upstream_latency_seconds_bucket{le="10",operation="login"} 768
pesu_auth_upstream_latency_seconds_bucket{le="20",operation="login"} 770
pesu_auth_upstream_latency_seconds_bucket{le="+Inf",operation="login"} 770
pesu_auth_upstream_latency_seconds_sum{operation="login"} 431.5
pesu_auth_upstream_latency_seconds_count{operation="login"} 770
pesu_auth_upstream_latency_seconds_sum{operation="profile_fetch"} 47.3
pesu_auth_upstream_latency_seconds_count{operation="profile_fetch"} 133
# HELP pesu_auth_upstream_circuit_state Circuit breaker per call to PESU Academy: 0 closed, 1 half-open, 2 open.
# TYPE pesu_auth_upstream_circuit_state gauge
pesu_auth_upstream_circuit_state{operation="login"} 0
pesu_auth_upstream_circuit_state{operation="profile_fetch"} 0
# HELP pesu_auth_upstream_circuit_opened_total Times each circuit breaker opened, failed trials included.
# TYPE pesu_auth_upstream_circuit_opened_total counter
pesu_auth_upstream_circuit_opened_total{operation="login"} 0
pesu_auth_upstream_circuit_opened_total{operation="profile_fetch"} 0
# HELP pesu_auth_http_clients_total Upstream HTTP client lifecycle. created minus closed is how many are still open.
# TYPE pesu_auth_http_clients_total counter
pesu_auth_http_clients_total{event="closed"} 770
pesu_auth_http_clients_total{event="created"} 771
# HELP pesu_auth_lifespan_events_total Application lifespan events, by kind.
# TYPE pesu_auth_lifespan_events_total counter
pesu_auth_lifespan_events_total{event="startup"} 1
# HELP pesu_auth_requests_in_flight Requests received but not yet answered.
# TYPE pesu_auth_requests_in_flight gauge
pesu_auth_requests_in_flight 1
# HELP pesu_auth_build_info The running version and environment, as labels. Always 1.
# TYPE pesu_auth_build_info gauge
pesu_auth_build_info{environment="production",version="5.0.0"} 1
# HELP pesu_auth_process_start_time_seconds Start time of the process since the Unix epoch, in seconds.
# TYPE pesu_auth_process_start_time_seconds gauge
pesu_auth_process_start_time_seconds 1757660400.12
```

</details>

## JSON response

The same numbers, with labels folded into object keys: `responsesByStatus` keyed by status code, `requestsByRoute` by
`"METHOD route-template"`, `errorsByType` by exception class. Latency objects add a pre-computed `averageSeconds`,
and the estimated `p50Seconds`, `p95Seconds` and `p99Seconds`
([Reading percentiles](#reading-percentiles)). They are `null` rather than absent when nothing has been recorded yet, so
the shape is stable. `buckets` is the histogram, keyed by upper bound.

<details>
<summary>Full example (<code>fmt=json</code>)</summary>

```json
{
  "build": {
    "environment": "production",
    "version": "5.0.0"
  },
  "startTimeSeconds": 1757660400.12,
  "uptimeSeconds": 86400.0,
  "requests": {
    "total": 1284,
    "success": 1102,
    "failed": 181
  },
  "latency": {
    "sumSeconds": 481.461,
    "count": 1283,
    "averageSeconds": 0.3752618862042089,
    "p50Seconds": 0.40479452054794524,
    "p95Seconds": 0.9164615384615382,
    "p99Seconds": 1.4475925925925939,
    "buckets": { "0.005": 508, "0.025": 513, "0.1": 513, "0.2": 513, "0.3": 523, "0.4": 631, "0.5": 850, "0.6": 1041, "0.8": 1181, "1": 1246, "1.5": 1273, "2.5": 1280, "5": 1280, "10": 1280, "20": 1283, "+Inf": 1283 }
  },
  "authentication": {
    "total": 774,
    "withProfile": 134,
    "withoutProfile": 640
  },
  "responsesByStatus": {
    "200": 1094,
    "308": 8,
    "400": 12,
    "401": 157,
    "429": 3,
    "500": 4,
    "502": 5
  },
  "requestsByRoute": {
    "GET /": {
      "requests": 8,
      "latency": {
        "sumSeconds": 0.08,
        "count": 8,
        "averageSeconds": 0.01,
        "p50Seconds": 0.009000000000000001,
        "p95Seconds": 0.0234,
        "p99Seconds": 0.02468,
        "buckets": { "0.005": 3, "0.025": 8, "0.1": 8, "0.2": 8, "0.3": 8, "0.4": 8, "0.5": 8, "0.6": 8, "0.8": 8, "1": 8, "1.5": 8, "2.5": 8, "5": 8, "10": 8, "20": 8, "+Inf": 8 }
      }
    },
    "GET /health": {
      "requests": 302,
      "latency": {
        "sumSeconds": 0.413,
        "count": 302,
        "averageSeconds": 0.0013675496688741722,
        "p50Seconds": 0.0025,
        "p95Seconds": 0.00475,
        "p99Seconds": 0.00495,
        "buckets": { "0.005": 302, "0.025": 302, "0.1": 302, "0.2": 302, "0.3": 302, "0.4": 302, "0.5": 302, "0.6": 302, "0.8": 302, "1": 302, "1.5": 302, "2.5": 302, "5": 302, "10": 302, "20": 302, "+Inf": 302 }
      }
    },
    "GET /metrics": {
      "requests": 180,
      "latency": {
        "sumSeconds": 0.36,
        "count": 180,
        "averageSeconds": 0.002,
        "p50Seconds": 0.0025,
        "p95Seconds": 0.00475,
        "p99Seconds": 0.00495,
        "buckets": { "0.005": 180, "0.025": 180, "0.1": 180, "0.2": 180, "0.3": 180, "0.4": 180, "0.5": 180, "0.6": 180, "0.8": 180, "1": 180, "1.5": 180, "2.5": 180, "5": 180, "10": 180, "20": 180, "+Inf": 180 }
      }
    },
    "GET /readme": {
      "requests": 8,
      "latency": {
        "sumSeconds": 0.008,
        "count": 8,
        "averageSeconds": 0.001,
        "p50Seconds": 0.0025,
        "p95Seconds": 0.00475,
        "p99Seconds": 0.00495,
        "buckets": { "0.005": 8, "0.025": 8, "0.1": 8, "0.2": 8, "0.3": 8, "0.4": 8, "0.5": 8, "0.6": 8, "0.8": 8, "1": 8, "1.5": 8, "2.5": 8, "5": 8, "10": 8, "20": 8, "+Inf": 8 }
      }
    },
    "POST /authenticate": {
      "requests": 786,
      "latency": {
        "sumSeconds": 480.6,
        "count": 785,
        "averageSeconds": 0.6122292993630574,
        "p50Seconds": 0.5212041884816754,
        "p95Seconds": 0.9930769230769231,
        "p99Seconds": 1.8071428571428538,
        "buckets": { "0.005": 15, "0.025": 15, "0.1": 15, "0.2": 15, "0.3": 25, "0.4": 133, "0.5": 352, "0.6": 543, "0.8": 683, "1": 748, "1.5": 775, "2.5": 782, "5": 782, "10": 782, "20": 785, "+Inf": 785 }
      }
    }
  },
  "errorsByType": {
    "AuthenticationError": 157,
    "ProfileFetchError": 3,
    "RateLimitError": 3,
    "RequestValidationError": 12,
    "RuntimeError": 4,
    "UpstreamError": 2
  },
  "requestsInFlight": 1,
  "failuresByFault": {
    "client": 172,
    "server": 9
  },
  "rateLimited": {
    "failed_logins": 1,
    "ip": 2
  },
  "validationErrorsByField": {
    "password": 4,
    "username": 8
  },
  "authenticationResults": {
    "failure": 169,
    "success": 604
  },
  "authenticationLatency": {
    "false": {
      "sumSeconds": 257.0,
      "count": 474,
      "averageSeconds": 0.5421940928270043,
      "p50Seconds": 0.5,
      "p95Seconds": 0.8695238095238091,
      "p99Seconds": 1.3287499999999994,
      "buckets": { "0.005": 0, "0.025": 0, "0.1": 0, "0.2": 0, "0.3": 7, "0.4": 78, "0.5": 237, "0.6": 368, "0.8": 443, "1": 464, "1.5": 472, "2.5": 474, "5": 474, "10": 474, "20": 474, "+Inf": 474 }
    },
    "true": {
      "sumSeconds": 108.2,
      "count": 130,
      "averageSeconds": 0.8323076923076923,
      "p50Seconds": 0.773913043478261,
      "p95Seconds": 1.4264705882352942,
      "p99Seconds": 2.174999999999997,
      "buckets": { "0.005": 0, "0.025": 0, "0.1": 0, "0.2": 0, "0.3": 0, "0.4": 0, "0.5": 6, "0.6": 25, "0.8": 71, "1": 109, "1.5": 126, "2.5": 130, "5": 130, "10": 130, "20": 130, "+Inf": 130 }
    }
  },
  "profileFieldFiltering": {
    "false": 90,
    "true": 40
  },
  "profileParseErrors": {
    "unknown_campus_code": 3
  },
  "upstream": {
    "login": {
      "success": 768,
      "error": 2,
      "cancelled": 0,
      "errorsByReason": {
        "response_timeout": 2
      },
      "latency": {
        "sumSeconds": 431.5,
        "count": 770,
        "averageSeconds": 0.5603896103896104,
        "p50Seconds": 0.49808429118773945,
        "p95Seconds": 0.867741935483871,
        "p99Seconds": 1.4291666666666647,
        "buckets": { "0.005": 0, "0.025": 0, "0.1": 0, "0.2": 0, "0.3": 12, "0.4": 129, "0.5": 390, "0.6": 603, "0.8": 721, "1": 752, "1.5": 764, "2.5": 768, "5": 768, "10": 768, "20": 770, "+Inf": 770 }
      },
      "responsesByStatus": {
        "200": 611,
        "401": 157
      }
    },
    "profile_fetch": {
      "success": 132,
      "error": 1,
      "cancelled": 0,
      "errorsByReason": {
        "response_timeout": 1
      },
      "latency": {
        "sumSeconds": 47.3,
        "count": 133,
        "averageSeconds": 0.35563909774436087,
        "p50Seconds": 0.26691176470588235,
        "p95Seconds": 0.4927777777777777,
        "p99Seconds": 0.7669999999999988,
        "buckets": { "0.005": 0, "0.025": 0, "0.1": 0, "0.2": 21, "0.3": 89, "0.4": 118, "0.5": 127, "0.6": 130, "0.8": 132, "1": 132, "1.5": 132, "2.5": 132, "5": 132, "10": 132, "20": 133, "+Inf": 133 }
      },
      "responsesByStatus": {
        "200": 130,
        "502": 2
      }
    }
  },
  "upstreamCircuitState": {
    "login": 0,
    "profile_fetch": 0
  },
  "upstreamCircuitOpened": {
    "login": 0,
    "profile_fetch": 0
  },
  "httpClients": {
    "closed": 770,
    "created": 771
  },
  "lifespanEvents": {
    "startup": 1
  }
}
```

</details>

## Protecting the endpoint

`/metrics` is **open unless a token is configured**, through the `METRICS_TOKEN` environment
variable.

| `METRICS_TOKEN` | Behaviour of `/metrics`                                               |
| --------------- | --------------------------------------------------------------------- |
| unset           | Open. A credential sent anyway is **ignored, not rejected**           |
| blank           | Same as unset; an empty value means "no token", not "the empty token" |
| set             | Every request must carry that token, in both formats                  |

```bash
# Deployed: an environment variable on the service
docker run --name pesu-auth -d -p 5000:5000 -e METRICS_TOKEN=<token> pesu-auth

# Running from source: pass it to the process
METRICS_TOKEN=<token> uv run python -m app.app
```

`.env` is read by the test suite, never by the application, so a token there does not protect a
running server.

A rejection carries `WWW-Authenticate: Bearer` and the same error body as every other failure.

```bash
curl http://localhost:5000/metrics                                   # 401
curl -H "Authorization: Bearer <token>" http://localhost:5000/metrics  # 200
```

The API Explorer at `/` shows a **Bearer token** password field for operations marked with bearer
security in the OpenAPI specification. When `METRICS_TOKEN` is set, enter it before sending the
request. A nonempty token is sent in the `Authorization: Bearer <token>` header and included in
**Copy request**. It is never saved to browser storage and is cleared when switching endpoints.
Copied commands contain any credentials you entered; do not share them publicly. Swagger UI at
`/docs` also supports tokens through its **Authorize** button.

The variable is read once at startup, so changing it needs a restart. No other endpoint is
affected; `/health` in particular stays open, since uptime monitors and the hosting platform's own
health check send no credentials.

## Scraping the endpoint

The default format is the Prometheus text exposition format precisely so that a scraper pointed at
this path needs no configuration. Any Prometheus-compatible collector works:

```yaml
scrape_configs:
  - job_name: pesu-auth
    metrics_path: /metrics
    scheme: https
    static_configs:
      - targets: [ "pesuauth.onrender.com" ]
    authorization:
      credentials: <token>   # omit when METRICS_TOKEN is unset
```

## Adding a metric

1. Define a `MetricFamily` in `app/metrics/collector.py` and add it to `FAMILIES`. Keep its labels to a fixed set of
   values; never use a raw path, a username, a client's IP address or anything else the caller controls. An
   unlabelled family is exposed at `0` from the start; a labelled one whose every value is known up front can list
   its label sets in `seeds` to be exposed the same way, as `upstream_circuit_state` does for its two operations.
1. Record it in exactly one layer: the middleware for anything about HTTP requests, an exception handler for anything
   about errors, or `app/pesu.py` for calls to PESU Academy.
1. Add it to the JSON view in `MetricsModel` and `MetricsModel.from_snapshot` in `app/models/metrics.py`.
1. Add it to the Prometheus and JSON examples in `app/docs/metrics.py` and in this page, and give it a row in
   [What each metric means](#what-each-metric-means). A unit test fails until every family has a row.
