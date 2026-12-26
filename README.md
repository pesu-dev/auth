# pesu-auth

[![CI Checks](https://img.shields.io/github/actions/workflow/status/pesu-dev/auth/ci_checks.yml?branch=dev&label=CI%20Checks)](https://github.com/pesu-dev/auth/actions/workflows/ci_checks.yml)
[![Deploy to Production](https://github.com/pesu-dev/auth/actions/workflows/deploy_prod.yml/badge.svg)](https://github.com/pesu-dev/auth/actions/workflows/deploy_prod.yml)
[![GHCR Image](https://img.shields.io/badge/GHCR-Docker%20Image-2496ED?logo=docker&logoColor=white)](https://github.com/pesu-dev/auth/pkgs/container/pesu-auth)

[![Docker Automated build](https://img.shields.io/docker/automated/pesudev/pesu-auth?logo=docker)](https://hub.docker.com/r/pesudev/pesu-auth/builds)
[![Docker Image Version (tag)](https://img.shields.io/docker/v/pesudev/pesu-auth/latest?logo=docker&label=build%20commit)](https://hub.docker.com/r/pesudev/pesu-auth/tags)
[![Docker Image Size (tag)](https://img.shields.io/docker/image-size/pesudev/pesu-auth/latest?logo=docker)](https://hub.docker.com/r/pesudev/pesu-auth)

A simple and lightweight API to authenticate PESU credentials using PESU Academy.

The API is secure and protects user privacy by not storing any user credentials. It only validates credentials and
returns the user's profile information. No personal data is stored.

### How it works

PESUAuth checks the username and password with [PESU Academy](https://www.pesuacademy.com/), through the same API
that the PESU Academy mobile app uses. If PESU Academy accepts them, the request succeeds; if it rejects them,
PESUAuth answers `401`. If you ask for the profile, PESUAuth fetches it too and returns it as a
[`ProfileObject`](#profileobject).

Credentials are only ever sent to PESU Academy, over HTTPS, and are never stored or logged. Nothing from one user's
sign-in is shared with another's.

To stop passwords being guessed through it, PESUAuth limits how many requests each client can send and how many
failed logins each username can have; see [Rate limits](#rate-limits).

> [!NOTE]
> PESU Academy's mobile API is not publicly documented and can change without notice. If it does, `/authenticate`
> may answer `422` or `502`, or return `null` for the profile fields that changed, until PESUAuth is updated to match.

## PESUAuth LIVE Deployment

[![Production API version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpesuauth.onrender.com%2Fopenapi.json&query=%24.info.version&label=production&color=blue&prefix=v&cacheSeconds=120)](https://pesuauth.onrender.com/)
[![Staging API version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpesuauth-dev.onrender.com%2Fopenapi.json&query=%24.info.version&label=staging&color=orange&prefix=v&cacheSeconds=120)](https://pesuauth-dev.onrender.com/)

- You can access the PESUAuth API endpoints [here](https://pesuauth.onrender.com/).
- You can view the health status of the API on the health check pages for
  [production](https://xzlk85cp.status.cron-job.org) and [staging](https://6ns95sgb.status.cron-job.org).
- You can view detailed metrics and KPIs for both environments on the
  [PESUAuth metrics dashboard](https://loyalplateau1250.grafana.net/public-dashboards/bd1df85e9420490f88978906b0d9fbdf),
  built from the counters that [`/metrics`](#metrics) exposes.

#### API Status

| **Environment** | **Check**                        | **Status**                                                                                                                                                                                           |
| --------------- | -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Production      | Docs                             | ![Docs](https://api.cron-job.org/jobs/4424640/69701a6f8df1d307/status-7.svg)                                                                                                                         |
| Production      | Health                           | ![Health](https://api.cron-job.org/jobs/6338038/9feb0f217be714ec/status-7.svg)                                                                                                                       |
| Production      | Authentication                   | ![Authentication](https://api.cron-job.org/jobs/5672615/1d744f1dc18fb505/status-7.svg)                                                                                                               |
| Production      | Authentication with Profile Data | ![Authentication with profile](https://api.cron-job.org/jobs/4424663/d5a30351867acec9/status-7.svg)                                                                                                  |
| Staging         | Docs                             | ![Docs](https://api.cron-job.org/jobs/6382167/bc84078c3b85999c/status-7.svg)                                                                                                                         |
| Staging         | Health                           | ![Health](https://api.cron-job.org/jobs/6382168/e38759ed59c0d9c1/status-7.svg)                                                                                                                       |
| Staging         | Authentication                   | ![Authentication](https://api.cron-job.org/jobs/6382175/226ee5764400bf01/status-7.svg)                                                                                                               |
| Staging         | Authentication with Profile Data | ![Authentication with profile](https://api.cron-job.org/jobs/6382173/5cff341ab10ab962/status-7.svg)                                                                                                  |
|                 | Detailed metrics and KPIs        | [![Grafana](https://img.shields.io/badge/Grafana-metrics%20%26%20KPIs-F46800?logo=grafana&logoColor=white)](https://loyalplateau1250.grafana.net/public-dashboards/bd1df85e9420490f88978906b0d9fbdf) |

> [!NOTE]
> All timestamps are in UTC.

> [!WARNING]
> Both environments are hosted on free tier servers located in Singapore. As a result, you *might* experience higher latencies and slower response times, compared to running the API locally or on a server closer to your location.

## How to run PESUAuth locally

Running the PESUAuth API locally is simple. Clone the repository and follow the steps below to get started.

> [!TIP]
> We recommend running the API locally using Docker for ease of use, the best performance, and lowest latency.

### Running with Docker

This is the easiest and recommended way to run the API locally. Ensure you have Docker installed on your system. Run the
following commands to start the API.

1. Build the Docker image either from the source code or pull the pre-built image from Docker Hub.

   1. You can build the Docker image from the source code by running the following command in the root directory of
      the repository.

      ```bash
      docker build . --tag pesu-auth
      ```

   1. You can also pull the pre-built Docker image
      from [Docker Hub](https://hub.docker.com/repository/docker/pesudev/pesu-auth/general) by running the
      following command:

      ```bash
      docker pull pesudev/pesu-auth:latest
      ```

1. Run the Docker container

   ```bash
   docker run --name pesu-auth -d -p 5000:5000 pesu-auth
   # If you pulled the pre-built image, use the following command instead:
   docker run --name pesu-auth -d -p 5000:5000 pesudev/pesu-auth:latest
   ```

1. Access the API at `http://localhost:5000/`

The image includes a `HEALTHCHECK` that calls `/health`. Run `docker ps` to see the container's health status.

If the container sits behind a reverse proxy of your own, tell it how many proxies append to `X-Forwarded-For`, so
that [rate limits](#rate-limits) apply to each client rather than to the proxy. For one proxy, such as nginx with
`proxy_add_x_forwarded_for`:

```bash
docker run --name pesu-auth -d -p 5000:5000 -e PESU_AUTH_TRUSTED_PROXIES=1 pesu-auth
```

### Running without Docker

If you don't have Docker installed, you can run the API natively. Ensure you have Python 3.14 or higher
installed on your system. We recommend using a package manager like [`uv`](https://docs.astral.sh/uv/) to manage
dependencies.

1. Install the dependencies.

   ```bash
   uv sync
   ```

1. Run the API using the following command.

   ```bash
   uv run python -m app.app
   ```

   You can set the port with `--port` or `PORT`. The priority order is `--port`, then `PORT`, then the default of `5000`.

   ```bash
   PORT=8080 uv run python -m app.app
   ```

1. Access the API as previously mentioned on `http://localhost:5000/`

## How to use the PESUAuth API

The API provides multiple endpoints for authentication, documentation, and monitoring.

| **Endpoint**    | **Method**    | **Description**                                        |
| --------------- | ------------- | ------------------------------------------------------ |
| `/`             | `GET`, `HEAD` | Serves the interactive API Explorer.                   |
| `/docs`         | `GET`, `HEAD` | Serves the standard Swagger UI documentation.          |
| `/redoc`        | `GET`, `HEAD` | Serves the ReDoc API documentation.                    |
| `/openapi.json` | `GET`, `HEAD` | Serves the OpenAPI specification used by both UIs.     |
| `/authenticate` | `POST`        | Authenticates a user using their PESU credentials.     |
| `/health`       | `GET`, `HEAD` | A health check endpoint to monitor the API's status.   |
| `/metrics`      | `GET`, `HEAD` | Exposes traffic and error counters. See `fmt` below.   |
| `/readme`       | `GET`, `HEAD` | Redirects to the project's official GitHub repository. |

The Explorer builds request controls and response examples from `/openapi.json`. Enter the
required credentials, choose whether to fetch a profile, and optionally select profile fields.
Unselected fields are omitted, so requesting a profile with no fields selected returns the full
profile. **Copy request** copies a curl command for the current inputs; **Send request** calls the
API. The response's **Copy** button copies only the body, without its status or timing. Next to the
name, the Explorer shows the version from `/openapi.json` and the environment from `/health`
(`development`, `staging` or `production`).

The specification is also in this repository as [`openapi.json`](openapi.json), with `0.0.0` in place of the version.

### Response headers

Every response includes the following baseline security headers:

- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: no-referrer`
- `X-Frame-Options: DENY`

Responses to `/authenticate` and `/health` also include:

- `Cache-Control: no-store`

A `429` or `503` from `/authenticate` also includes `Retry-After`: the number of seconds to wait before trying again.

Every response also includes an `X-Request-ID` header. Quote it when reporting a problem so we can find your request in
the application logs. The app prefers a valid `Rndr-Id` supplied by Render, then a valid caller-supplied
`X-Request-ID`. If neither is valid, it generates a UUIDv4 hex ID. A valid ID contains 1–128 ASCII letters, digits, or
the characters `.`, `_`, and `-`.

### Errors

Every error this API renders, on every route, has the same body, with `status` set to `false`:

```json
{
  "status": false,
  "code": "INVALID_CREDENTIALS",
  "message": "Invalid username or password, or user does not exist.",
  "timestamp": "2024-07-28T22:30:10.103368+05:30"
}
```

To react to a specific error, compare its `code`, not its `message`. **Codes are stable**: they are never renamed or
reused, only added. Messages may change. Treat a code you do not know by its HTTP status.

| **Code**                   | **Status** | **When**                                                                                                                    |
| -------------------------- | ---------- | --------------------------------------------------------------------------------------------------------------------------- |
| `VALIDATION_ERROR`         | `400`      | The request body or query failed validation, a body that is not well-formed JSON included. The message names what was wrong |
| `REQUEST_BODY_PARSE_ERROR` | `400`      | The body could not be read at all, such as JSON that is not valid UTF-8                                                     |
| `INVALID_CREDENTIALS`      | `401`      | PESU Academy rejected the username or password                                                                              |
| `METRICS_TOKEN_INVALID`    | `401`      | `/metrics` is protected, and the request did not carry its token                                                            |
| `ROUTE_NOT_FOUND`          | `404`      | No route serves the path                                                                                                    |
| `METHOD_NOT_ALLOWED`       | `405`      | The path is not served for the method. The `Allow` header lists the methods it is served for                                |
| `PROFILE_PARSE_ERROR`      | `422`      | PESU Academy's profile response could not be parsed, or held no profile                                                     |
| `RATE_LIMITED`             | `429`      | Too many requests from this client, or too many failed logins for this username                                             |
| `INTERNAL_ERROR`           | `500`      | An unexpected failure in pesu-auth                                                                                          |
| `UPSTREAM_ERROR`           | `502`      | The login failed: PESU Academy could not be reached, timed out, or answered unexpectedly                                    |
| `PROFILE_FETCH_ERROR`      | `502`      | The login succeeded, but fetching the profile failed or timed out, or PESU Academy declined to serve it                     |
| `UPSTREAM_UNAVAILABLE`     | `503`      | PESU Academy has been failing, so logins are paused for a while                                                             |
| `PROFILE_UNAVAILABLE`      | `503`      | Only PESU Academy's profile calls have been failing. The same request without the profile still works                       |
| `SERVER_BUSY`              | `503`      | Too many logins are already in progress                                                                                     |
| `HTTP_ERROR`               | any other  | Any other error raised by the web framework                                                                                 |

### `/authenticate`

You can send a request to the `/authenticate` endpoint with the user's credentials and the API will return a JSON
object, with the user's profile information if requested.

#### Request Parameters

| **Parameter** | **Optional** | **Type**    | **Default** | **Description**                                                                                                                                                                                                                                                                                            |
| ------------- | ------------ | ----------- | ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `username`    | No           | `str`       |             | The user's SRN, PRN, email address, or phone number. Maximum length is **96 characters**.                                                                                                                                                                                                                  |
| `password`    | No           | `str`       |             | The user's password, up to **128 characters**, counted exactly as typed. It is sent only to PESU Academy, and never stored or logged.                                                                                                                                                                      |
| `profile`     | Yes          | `boolean`   | `False`     | Whether to fetch profile information. This makes a second call to PESU Academy, so it takes longer                                                                                                                                                                                                         |
| `fields`      | Yes          | `list[str]` | `None`      | Which [`ProfileObject`](#profileobject) fields to return. A list can only be given when `profile` is `true`; otherwise the request is a `400`. If not provided or `null`, all fields are returned. Repeated names are ignored. Fields come back in the table's order, whatever order they are asked for in |

The request body is validated strictly. A missing or empty `username` or `password`, one that is not valid text, a `username` with a
line break or another invisible character, a value of the wrong type (such as
the string `"true"` for `profile`), an unknown key, an empty `fields` list, `fields` without `profile: true`, or an unknown field name is rejected with a
`400`. So is a body that cannot be read at all, such as JSON that is not valid UTF-8, with the fixed message
`Could not parse request body.` and a code of its own, `REQUEST_BODY_PARSE_ERROR`; every other `400`, malformed JSON
included, is a `VALIDATION_ERROR`.

#### Responses

| **Code** | **When**                                                                                                                                   |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `200`    | The credentials are valid. `profile` is included if it was requested                                                                       |
| `400`    | The request body failed validation, as described above                                                                                     |
| `401`    | PESU Academy rejected the credentials: a wrong password, or a user that does not exist                                                     |
| `422`    | PESU Academy's profile response could not be parsed or held no profile, which means their API changed. Only when the profile was requested |
| `429`    | Too many requests from this client, or too many failed logins for this username. See [Rate limits](#rate-limits)                           |
| `500`    | An unexpected failure, rendered by the catch-all handler                                                                                   |
| `502`    | PESU Academy could not be reached, timed out, or answered the login or profile request unexpectedly                                        |
| `503`    | The request was not sent to PESU Academy: it has been failing, or too many logins are in progress. See [Rate limits](#rate-limits)         |

Every error has the body described in [Errors](#errors), whose `code` tells apart errors that share a status, such as
the two `502`s and the three `503`s.

#### Rate limits

`/authenticate` has two limits, both checked before anything is sent to PESU Academy:

- **20 requests a minute from each client IP address.** Requests that fail validation do not count. When you call
  pesu-auth from your own backend, every user of your app shares that backend's limit.
- **5 failed logins in 15 minutes for each username.** Only a wrong password or an unknown user counts, and a
  successful login resets the count. While a username is over its limit, every login for it gets a `429`, the right
  password included. Letter case does not matter, but an account's SRN, PRN, email and phone number are each limited
  separately. Logins still in progress count towards the limit, so no more than 5 logins for one username run at once.

A request over either limit gets a `429` with `Retry-After`. Wait that many seconds before trying again; retrying
sooner only gets another `429`. A `503` carries `Retry-After` too. It means PESU Academy has been failing, so for 30
seconds pesu-auth answers at once rather than making every login wait for it to time out, or that 20 logins are
already in progress. The login and the profile are paused separately: while only PESU Academy's profile calls are
failing, a request with `profile: true` gets a `503` whose code is `PROFILE_UNAVAILABLE`, and the same request without
the profile still works.

These are the defaults. When you run pesu-auth yourself, you can change each limit and its window, or turn a limit off
with `0`, through the variables in [docs/development.md](docs/development.md#configuration). The 30 seconds and the 20
logins are fixed.

#### Response Object

On authentication, it returns the following parameters in a JSON object. If the authentication was successful and
profile data was requested, the response's `profile` key will store a dictionary with a user's profile information.
**On an unsuccessful sign-in, this field will not exist**.

| **Field**   | **Type**        | **Description**                                                          |
| ----------- | --------------- | ------------------------------------------------------------------------ |
| `status`    | `boolean`       | A flag indicating whether the overall request was successful             |
| `profile`   | `ProfileObject` | A nested map storing the profile information, returned only if requested |
| `message`   | `str`           | A message that provides information corresponding to the status          |
| `timestamp` | `datetime`      | The time of the request, as an ISO 8601 timestamp in IST (`+05:30`)      |

##### `ProfileObject`

This object contains the user's profile information, which is returned only if the `profile` parameter is set to `True`.
If the authentication fails, this field will not be present in the response.

Only the fields in the table below can be requested; any other name in `fields` is a `400`. A requested field is never left out for having no value, and **any field can be `null`** when PESU Academy has no value for it, does not send it, or sends it in an
unexpected shape. PESU Academy marks a missing value with `null` or an empty string, and both become `null`; any other text, `"NA"` included, is returned as
PESU Academy stores it, with surrounding whitespace trimmed. Fields come back in the order of the table below.

| **Field**         | **Type** | **Description**                                                                                                                                                                                                                                                 |
| ----------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `name`            | `str`    | Full name of the user                                                                                                                                                                                                                                           |
| `prn`             | `str`    | PRN of the user: `PES`, the campus digit, the year of joining and a 5-digit number, such as `PES1202000001`                                                                                                                                                     |
| `srn`             | `str`    | SRN of the user: `PES`, the campus digit, the program (`UG`, `PG`, ...), the last two digits of the year of joining, the branch and a 3-digit number, such as `PES1UG20CS001`. For students who joined before SRNs were introduced, it is the same as their PRN |
| `program`         | `str`    | Academic program as PESU Academy writes it, such as `B.Tech.`; PESU Academy sends no full name.                                                                                                                                                                 |
| `branch`          | `str`    | Full name of the branch, such as `Computer Science and Engineering`                                                                                                                                                                                             |
| `semester`        | `str`    | Current semester, as PESU Academy writes it, such as `Sem-4`                                                                                                                                                                                                    |
| `section`         | `str`    | Current section, such as `Section C`                                                                                                                                                                                                                            |
| `email`           | `str`    | Email address registered with PESU                                                                                                                                                                                                                              |
| `mobile`          | `str`    | Mobile number registered with PESU                                                                                                                                                                                                                              |
| `campusCode`      | `int`    | `1` for `PES University (Ring Road)`, `2` for `PES University (Electronic City)`; `null` for any other campus name                                                                                                                                              |
| `campus`          | `str`    | Name of the campus's institute as PESU Academy writes it, such as `PES University (Ring Road)`                                                                                                                                                                  |
| `firstName`       | `str`    | First name of the user                                                                                                                                                                                                                                          |
| `middleName`      | `str`    | Middle name of the user, or `null` if they have none                                                                                                                                                                                                            |
| `lastName`        | `str`    | Last name of the user                                                                                                                                                                                                                                           |
| `branchShortCode` | `str`    | Abbreviation of the branch, such as `CSE`                                                                                                                                                                                                                       |
| `gender`          | `str`    | Gender of the user, as recorded by PESU                                                                                                                                                                                                                         |
| `dateOfBirth`     | `str`    | Date of birth, as `YYYY-MM-DD`                                                                                                                                                                                                                                  |

Everything else in PESU Academy's profile information, such as the photo, blood group, addresses, parents' details and marks, is
discarded and never returned, and cannot be requested in `fields`.

### `/health`

Answers `200` whenever the process is serving; a `500` would come from the catch-all handler, as on any other endpoint.

This endpoint can be used to check the health of the API. It's useful for monitoring and uptime checks. This endpoint
does not take any request parameters. Like every `GET` endpoint, it also answers `HEAD`, with the same status and
headers and no body, for monitors that check that way.

#### Response Object

A `200` has these fields. An error has the body described in [Errors](#errors) instead.

| **Field**     | **Type**   | **Description**                                                                |
| ------------- | ---------- | ------------------------------------------------------------------------------ |
| `status`      | `boolean`  | Always `true`                                                                  |
| `message`     | `str`      | Always "ok"                                                                    |
| `timestamp`   | `datetime` | A timezone offset timestamp indicating the time of the health check            |
| `version`     | `str`      | The version of pesu-auth that is running                                       |
| `environment` | `str`      | The deployment this instance runs as: `development`, `staging` or `production` |

`environment` comes from the `PESU_AUTH_ENVIRONMENT` environment variable, read once at startup. It is `development`
when the variable is unset, and any value other than `development`, `staging` or `production` stops the app from
starting. See [Configuration](docs/development.md#configuration).

### `/metrics`

This endpoint exposes counters describing the traffic this process has served and the work it did to serve it. The
counters are kept in memory and reset to zero when the process restarts. It takes no request parameters other than the
format selector below.

#### Query Parameters

| **Field** | **Type** | **Description**                                                                        |
| --------- | -------- | -------------------------------------------------------------------------------------- |
| `fmt`     | `str`    | `prometheus` (default) for the text exposition format, or `json` for the same counters |

The default is `prometheus` because that is what a scraper pointed at this path expects. An unrecognised value is a
`400`, like any other validation failure.

```bash
curl http://localhost:5000/metrics                  # Prometheus text, for a scraper
curl http://localhost:5000/metrics?fmt=json | jq    # the same numbers, for a human
```

The endpoint is open unless the `METRICS_TOKEN` environment variable is set. When it is, every request must carry that
token as a bearer token:

```bash
METRICS_TOKEN=<token> uv run python -m app.app
curl -H "Authorization: Bearer <token>" http://localhost:5000/metrics
```

#### Responses

| **Code** | **When**                                                                                   |
| -------- | ------------------------------------------------------------------------------------------ |
| `200`    | The counters, in the format named by `fmt`                                                 |
| `400`    | `fmt` was something other than `prometheus` or `json`                                      |
| `401`    | A token is configured and the request did not carry it. Carries `WWW-Authenticate: Bearer` |
| `500`    | An unexpected failure, rendered by the catch-all handler like on any other endpoint        |

Latencies are histograms, and the JSON view adds the average and the estimated 50th, 95th and 99th percentiles.

See [docs/metrics.md](docs/metrics.md) for how the counters are collected, what each metric means, how to read the
percentiles, full example responses, and how to protect and scrape the endpoint.

### `/readme`

This endpoint redirects to the project's official GitHub repository with a `308`, and takes no request parameters. A `500` would come from the catch-all handler, as on any other endpoint.

### Calling pesu-auth from a web app

pesu-auth sends no CORS headers, on purpose, so JavaScript on another origin cannot use `/authenticate` from a browser.
A JSON request needs a preflight `OPTIONS` request first, which gets a `405`, so the browser never sends it. A request
that skips the preflight, with a plain-text or form body, gets a `400` before it reaches PESU Academy, and the page
cannot read either answer.

`/authenticate` takes a student's PESU password. If any website could call it straight from the browser, a phishing
page could collect passwords and check them through pesu-auth in one step. Server-to-server calls are not affected by
CORS, so call pesu-auth from your application's own backend. The password then travels only from the student's browser
to the app they chose, and from there to pesu-auth over HTTPS.

```python
import httpx

# Runs on your server, in the handler that receives the student's login form.
response = httpx.post(
    "https://pesuauth.onrender.com/authenticate",
    json={"username": username, "password": password, "profile": True},
    timeout=30,  # httpx gives up after 5 s by default; a sign-in can take longer when PESU Academy is slow
)
result = response.json()
```

The API Explorer at `/` and Swagger UI at `/docs` work because they are served from pesu-auth's own origin.

### Integrating your application with the PESUAuth API

Here is a request for a user's full profile, and the response.

```bash
curl -X POST http://localhost:5000/authenticate \
-H "Content-Type: application/json" \
-d '{
    "username": "your SRN, PRN, email or phone number here",
    "password": "your password here",
    "profile": true
}'
```

```json
{
  "status": true,
  "profile": {
    "name": "John Doe",
    "prn": "PES1202000001",
    "srn": "PES1UG20CS001",
    "program": "B.Tech.",
    "branch": "Computer Science and Engineering",
    "semester": "Sem-4",
    "section": "Section C",
    "email": "johndoe@gmail.com",
    "mobile": "1234567890",
    "campusCode": 1,
    "campus": "PES University (Ring Road)",
    "firstName": "John",
    "middleName": null,
    "lastName": "Doe",
    "branchShortCode": "CSE",
    "gender": "Male",
    "dateOfBirth": "2002-01-31"
  },
  "message": "Login successful.",
  "timestamp": "2024-07-28T22:30:10.103368+05:30"
}
```

## Contributing to PESUAuth

Made with ❤️ by

[![Contributors](https://contrib.rocks/image?repo=pesu-dev/auth&nocache=1)](https://github.com/pesu-dev/auth/graphs/contributors)

*Powered by [contrib.rocks](https://contrib.rocks)*

If you'd like to contribute, please follow our [contribution guidelines](.github/CONTRIBUTING.md). How the service works,
and how to develop, test and deploy it, is documented in [`docs/`](docs).
