#!/bin/sh
# Optional injected network delay on this container's egress (needs cap_add NET_ADMIN).
set -e
if [ "${NETEM_DELAY_MS:-0}" != "0" ]; then
  if [ "${NETEM_JITTER_MS:-0}" != "0" ]; then
    tc qdisc add dev eth0 root netem delay "${NETEM_DELAY_MS}ms" "${NETEM_JITTER_MS}ms"
  else
    tc qdisc add dev eth0 root netem delay "${NETEM_DELAY_MS}ms"
  fi
  echo "netem: eth0 egress delay ${NETEM_DELAY_MS}ms jitter ${NETEM_JITTER_MS:-0}ms"
fi
exec python -m distributed.ledger.server "$@"
