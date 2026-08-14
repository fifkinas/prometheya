#!/bin/sh
# Frontend container entrypoint.
#
# 1. Enables the TLS server only when the Let's Encrypt certificate exists —
#    nginx refuses to start on a missing certificate file, and that must not
#    take the plain-http LAN path down with it. After the FIRST certificate is
#    issued, restart the container so this check runs again.
# 2. Reloads nginx every 6 hours so a certificate renewed by the certbot
#    sidecar is picked up without anyone touching the server.
set -eu

CERT=/etc/letsencrypt/live/svarog.net.ua/fullchain.pem
SSL_CONF_SRC=/etc/nginx/ssl-available/nginx-ssl.conf
SSL_CONF=/etc/nginx/conf.d/ssl.conf

if [ -f "$CERT" ]; then
    cp "$SSL_CONF_SRC" "$SSL_CONF"
    echo "TLS certificate found - https server enabled"
else
    rm -f "$SSL_CONF"
    echo "TLS certificate not found - serving plain http only" >&2
fi

while :; do
    sleep 6h
    nginx -s reload 2>/dev/null || true
done &

exec nginx -g "daemon off;"
