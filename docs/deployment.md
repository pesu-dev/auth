# Deployment

There are two environments, both hosted on Render:

- **Staging**: https://pesuauth-dev.onrender.com - [Status Page](https://6ns95sgb.status.cron-job.org/)
- **Production**: https://pesuauth.onrender.com - [Status Page](https://xzlk85cp.status.cron-job.org/)

Both deploy workflows only run on `dev`, so always pick `dev` when starting one by hand.

## Environment variables

Each service sets:

- `PESU_AUTH_ENVIRONMENT` to `staging` or `production`, which `/health` reports.
- `PESU_AUTH_TRUSTED_PROXIES` to `3`, so that the rate limits apply to each client. The hosting platform's proxy is the
  peer for every request, and the client's address is the third entry of `X-Forwarded-For` from the right
  ([architecture.md](architecture.md#finding-the-clients-address)). Without it the app refuses to start in `staging` and
  `production`, so a deploy fails, and a production release rolls back.

The rate limits use their defaults unless the `PESU_AUTH_*` variables in [development.md](development.md#configuration)
are set. Set a variable on staging before merging a change that needs it, since pull request previews take staging's
variables, and on production before the next release.

## Staging

Every merge to `dev` is deployed to staging automatically, once CI passes. If newer commits have landed on `dev` in the
meantime, only the newest one is deployed. You can also deploy the latest `dev` by hand.

## Pull request previews

Render deploys every pull request to its own preview, `https://pesuauth-dev-pr-<number>.onrender.com`, and removes it
when the pull request is closed or merged. A preview is a copy of the staging service running the pull request's code,
with staging's environment variables, so its `/health` reports `staging`. It runs code nobody has reviewed yet: use it
to check a change, never as an API to depend on, and never sign in to it with your own PESU Academy credentials, since
the pull request's code could log them.

## Production

Maintainers release to production by hand. A release always deploys the latest commit on `dev`:

1. **Checks.** CI must have passed on that commit, and its version must be newer than the last release.
1. **Approval.** A member of `auth-maintainers` approves the release.
1. **Deploy.** The commit is deployed to production. If the deploy fails, production is rolled back to the commit it
   was running before.
1. **Release.** The Docker image is published to Docker Hub and GHCR, tagged `vX.Y.Z`, `latest` and `prod`, and a
   GitHub Release is created.
1. **Update `main`.** `main` is moved to the released commit, so it always matches production.

If a run fails after the deploy, production is already running the new version. Fix the problem and use **Re-run
failed jobs** to finish the release.

Don't cancel a run while it is deploying: the deploy keeps going on Render without being released or rolled back. If
that happens, roll back from the Render dashboard, or start a new run.

## Docker images

Each release is published as `pesudev/pesu-auth` on Docker Hub and `ghcr.io/pesu-dev/pesu-auth` on GHCR, for
`linux/amd64` and `linux/arm64`, tagged with its version (`vX.Y.Z`). The `latest` and `prod` tags always point at the
newest release.

## Monitoring

- The status pages above check both environments' docs, health and authentication regularly.
- Read metrics directly from `/metrics` on each environment; add `?fmt=json` to read them by hand. In production,
  `/metrics` requires the `METRICS_TOKEN` described in [Protecting the endpoint](metrics.md#protecting-the-endpoint).
  The counters reset when a service restarts, which on Render is often.
- A `503` from the authentication checks means calls to PESU Academy are paused because it has been failing
  (`upstream_circuit_state{operation="login"}` reads `2`, and `errors_total` counts `UpstreamUnavailableError`), or that
  20 logins were already in progress (`ServerBusyError`). When only the profile calls are failing,
  `upstream_circuit_state{operation="profile_fetch"}` reads `2`, only checks that ask for the profile get a `503`, and
  `errors_total` counts `ProfileUnavailableError`; see [architecture.md](architecture.md#calls-to-pesu-academy). Clients
  turned away by the rate limits show up as `RateLimitError` in `errors_total`, and `rate_limited_total` says which limit.
- To tell whether PESU Academy failed since the last look, even if it is fine now, read `upstream_errors_total` (calls
  that got no answer), the `5xx` statuses in `upstream_responses_total`, and `upstream_circuit_opened_total` (5 failures
  in a row, of either kind). All of them start again at zero with every restart; `build_info` says which release is
  running.
