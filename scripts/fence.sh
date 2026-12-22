#!/bin/sh
# The network fence: Scout's container can reach the internet, but not your network or this machine.
# Run as root on the Linux machine that runs Docker, after each boot. It's safe to run again.
# Usage: [AGENT=address] fence.sh [address:port ...]
#   AGENT         the only other machine that may connect to Scout
#   address:port  private services Scout may use, such as SearXNG or an Approver
set -eu

# Fill a chain of our own, then send the container's traffic through it.
iptables -N SCOUT 2>/dev/null || iptables -F SCOUT
iptables -A SCOUT -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
for service in "$@"; do
  iptables -A SCOUT -p tcp -d "${service%:*}" --dport "${service##*:}" -j RETURN
done
for range in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 \
  192.0.0.0/24 192.168/16 198.18.0.0/15 224.0.0.0/3; do
  iptables -A SCOUT -d "$range" -j DROP
done
# This machine's own addresses, public ones included.
iptables -A SCOUT -m addrtype --dst-type LOCAL -j DROP

# What comes in from other machines.
iptables -N SCOUT-IN 2>/dev/null || iptables -F SCOUT-IN
if [ -n "${AGENT:-}" ]; then
  iptables -A SCOUT-IN -m conntrack --ctstate NEW ! -s "$AGENT" -j DROP
fi
iptables -C DOCKER-USER -o scout0 ! -i scout0 -j SCOUT-IN 2>/dev/null ||
  iptables -I DOCKER-USER -o scout0 ! -i scout0 -j SCOUT-IN

for chain in DOCKER-USER INPUT; do
  iptables -C "$chain" -i scout0 -j SCOUT 2>/dev/null || iptables -I "$chain" -i scout0 -j SCOUT
done
echo "The fence is up."
