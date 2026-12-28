#!/bin/sh
# The network fence: Scout's container can reach the internet, but not your network or this machine.
# Run as root on the Linux machine that runs Docker, before Scout starts and after each boot.
# It's safe to run again: the rules change all at once, or not at all if something is wrong.
# Usage: [AGENT=address] [TILL=address] fence.sh [address:port ...]
#   AGENT         the only other machine that may connect to Scout. Without it, none can
#   TILL          the only other machine that may take the browser over for a checkout (port 9444)
#   address:port  private services Scout may use, such as SearXNG or an Approver
set -eu

rules() {
  echo "*filter"
  echo ":SCOUT - [0:0]"
  echo "-A SCOUT -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN"
  echo "-A SCOUT -o scout0 -p tcp --dport 9443 -j RETURN" # Scout to its browser, when that has its own container
  for service in "$@"; do
    echo "-A SCOUT -p tcp -d ${service%:*} --dport ${service##*:} -j RETURN"
  done
  for range in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 172.16.0.0/12 \
    192.0.0.0/24 192.168/16 198.18.0.0/15 224.0.0.0/3; do
    echo "-A SCOUT -d $range -j DROP"
  done
  # This machine's own addresses, public ones included.
  echo "-A SCOUT -m addrtype --dst-type LOCAL -j DROP"

  echo ":SCOUT-IN - [0:0]" # what comes in from other machines
  echo "-A SCOUT-IN -p tcp --dport 9444 -m conntrack --ctstate NEW ${TILL:+! -s $TILL} -j DROP"
  echo "-A SCOUT-IN -p tcp --dport 9444 -j RETURN"
  echo "-A SCOUT-IN -m conntrack --ctstate NEW ${AGENT:+! -s $AGENT} -j DROP"
  echo "COMMIT"
}

for service in "$@"; do
  if ! echo "$service" | grep -qxE '[0-9.]+:[0-9]+'; then
    echo "Not changed: '$service' must be an address and a port, such as 10.0.0.6:8080" >&2
    exit 1
  fi
done
rules "$@" | iptables-restore --noflush
if ! iptables -S SCOUT | grep -q '192\.168\.0\.0/16 -j DROP'; then
  echo "The fence isn't right: this iptables misread a range. Don't start Scout." >&2
  exit 1
fi

for chain in DOCKER-USER INPUT; do
  iptables -C "$chain" -i scout0 -j SCOUT 2>/dev/null || iptables -I "$chain" -i scout0 -j SCOUT
done
iptables -C DOCKER-USER -o scout0 ! -i scout0 -j SCOUT-IN 2>/dev/null ||
  iptables -I DOCKER-USER -o scout0 ! -i scout0 -j SCOUT-IN
echo "The fence is up."
