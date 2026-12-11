# Packaged SOGo session probe

This disposable fixture runs Ubuntu 26.04, SOGo 5.12.4-1.2, MariaDB and
memcached. SOGo uses native SQL login with domain-aware mailbox identities
and proxy authentication disabled. The probe calls the native SOGo listener
with the fixed HTTPS WebObjects origin headers used by the session adapter. The
container has no external network or published ports during the checks.

From the repository root:

```sh
docker build --tag sogo-files-sogo-probe tests/packaged_sogo
docker run --rm --network none \
  --mount "type=bind,source=$PWD,target=/source,readonly" \
  sogo-files-sogo-probe bash /source/tests/packaged_sogo/setup.sh
```

The probe exercises the bridge session adapter against this exact packaged server. It also runs the packaged `sogo-tool expire-sessions` action against
fixture sessions and confirms that the saved cookie stops working. A timer
or cron job owns idle session expiry. The distro cron entry ships commented.
All SQL and session data are discarded when the container exits. The probe
prints only status codes, the fixture mailboxes, and redirect destinations.
