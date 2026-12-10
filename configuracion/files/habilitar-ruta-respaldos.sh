#!/bin/sh
set -eu

permitir() {
    /usr/sbin/iptables -w -C DOCKER-USER "$@" 2>/dev/null ||
        /usr/sbin/iptables -w -I DOCKER-USER 1 "$@"
}

permitir -i ens3 -o wg0 -s 10.10.17.10/32 -d 10.20.1.10/32 -p tcp --dport 5432 \
    -m conntrack --ctstate NEW,ESTABLISHED -j ACCEPT
permitir -i wg0 -o ens3 -s 10.20.1.10/32 -d 10.10.17.10/32 -p tcp --sport 5432 \
    -m conntrack --ctstate ESTABLISHED -j ACCEPT
