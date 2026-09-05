# Load test (G12.2)

`journey.js` soaks the sandbox verification journey with k6 at a fixed
arrival rate (`RATE` is HTTP requests per second; a journey is six) and asserts the latency budget from `docs/pipeline.html`
(extract p95 < 5 s, face p95 < 6 s, everything p95 < 8 s, errors < 0.1%).

    bash cbx.sh load <name>                    # 100 req/s (~17 journeys/s) × 10 min against the box's quick API
    RATE=10 DURATION=1m bash cbx.sh load demo  # a smoke of the script itself
    docker run --rm --network host -w /load -v "$PWD/e2e/load:/load" -v "$PWD/e2e/artifacts:/load/artifacts" \
      -e API_URL=http://localhost:8001 grafana/k6:1.3.0 run /load/journey.js

Manual trigger only in CI: `.github/workflows/load.yml` (`workflow_dispatch`)
boots a quick-mode API in the job and runs the same script; a remote target
needs the `i_know_this_is_not_production` input, and anything that looks like
a real host is refused by the script itself. Never point it at production.

Writes `e2e/artifacts/load-summary.{txt,json}`; the txt is what a PR quotes.

Virtual users are hard-capped at ten seconds of journeys in flight: a target
that cannot keep up fails the `dropped_iterations` threshold instead of k6
piling VUs onto a shared machine. The first run at 100 *journeys*/s did
exactly that to the box, which is why the rate is requests.
