#!/usr/bin/env bash
set -euo pipefail

tempo_bin="${TEMPO_BIN:-$HOME/.tempo/bin/tempo}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
run_id="$(date -u +%Y%m%dT%H%M%SZ)"
output_dir="${1:-$repo_root/.research/bitcoin-$run_id}"

mkdir -p "$output_dir"

finish() {
  printf 'Research artifacts: %s\n' "$output_dir"
}
trap finish EXIT

if [[ ! -x "$tempo_bin" ]]; then
  printf 'Tempo CLI not found at %s\n' "$tempo_bin" >&2
  exit 1
fi

"$tempo_bin" wallet whoami -t > "$output_dir/wallet-before.txt"

run_paid_request() {
  local name="$1"
  local cap="$2"
  local url="$3"
  local payload="$4"

  printf 'Dry run: %s (cap $%s)\n' "$name" "$cap"
  "$tempo_bin" request \
    --dry-run \
    --max-spend "$cap" \
    --timeout 90 \
    --dump-header "$output_dir/$name-challenge.headers" \
    --json "$payload" \
    "$url" > "$output_dir/$name-challenge.json"

  printf 'Paid request: %s\n' "$name"
  "$tempo_bin" request \
    --max-spend "$cap" \
    --timeout 90 \
    --dump-header "$output_dir/$name-receipt.headers" \
    --write-meta "$output_dir/$name-meta.json" \
    --output "$output_dir/$name.json" \
    --json "$payload" \
    "$url"

  test -s "$output_dir/$name.json"
}

# Fixed service charges: 5 * $0.004 + 2 * $0.010 = $0.040.
run_paid_request \
  bitcoin-price-technicals \
  0.004 \
  https://firecrawl.mpp.tempo.xyz/v1/search \
  '{"query":"Bitcoin current price technical analysis 20 day 50 day 200 day moving average support resistance August 2026","limit":6}'

run_paid_request \
  bitcoin-news-sentiment \
  0.004 \
  https://firecrawl.mpp.tempo.xyz/v1/search \
  '{"query":"Bitcoin news sentiment macro catalysts Federal Reserve liquidity August 2026","limit":6}'

run_paid_request \
  bitcoin-etf-flows \
  0.004 \
  https://firecrawl.mpp.tempo.xyz/v1/search \
  '{"query":"Bitcoin spot ETF net flows latest July August 2026 institutional demand","limit":6}'

run_paid_request \
  bitcoin-derivatives \
  0.004 \
  https://firecrawl.mpp.tempo.xyz/v1/search \
  '{"query":"Bitcoin derivatives funding rate open interest options skew liquidation levels August 2026","limit":6}'

run_paid_request \
  bitcoin-cycle-metrics \
  0.004 \
  https://firecrawl.mpp.tempo.xyz/v1/search \
  '{"query":"Bitcoin cycle indicators MVRV realized price long term holder supply August 2026","limit":6}'

run_paid_request \
  bitcoin-cycle-history \
  0.010 \
  https://parallelmpp.dev/api/search \
  '{"query":"Compare the 2013, 2017, 2021, and post-2024 Bitcoin bull and bust cycles. Focus on halving-to-peak timing, drawdowns, cycle length, and what those analogs imply in August 2026. Cite data sources.","mode":"one-shot"}'

run_paid_request \
  bitcoin-outlook \
  0.010 \
  https://parallelmpp.dev/api/search \
  '{"query":"Bitcoin price outlook for August through October 2026. Find current cycle position, spot ETF flows, derivatives positioning, macro catalysts, key support and resistance, and cite recent primary or data sources.","mode":"one-shot"}'

"$tempo_bin" wallet whoami -t > "$output_dir/wallet-after.txt"
printf 'Completed seven requests with a fixed service-payment cap of $0.040.\n'
