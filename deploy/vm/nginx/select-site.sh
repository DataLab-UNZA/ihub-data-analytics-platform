#!/bin/sh
# Runs as the nginx container's entry point (compose.yaml), before Nginx starts: writes the
# configuration into conf.d, choosing HTTPS when deploy/vm/ihub-cert has issued a
# certificate (ADR-029), else HTTP only. Then starts Nginx through the image's own entry point.
set -eu

src=/etc/nginx/ihub
live=/etc/letsencrypt/live/ihub
domain=$(cat /etc/letsencrypt/ihub-domain 2>/dev/null || true)

rm -f /etc/nginx/conf.d/*.conf
cp "$src/common.conf" /etc/nginx/conf.d/00-ihub-common.conf
if [ -s "$live/fullchain.pem" ] && [ -s "$live/privkey.pem" ] &&
  printf '%s' "$domain" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$'; then
  sed "s/__IHUB_DOMAIN__/$domain/g" "$src/site-https.conf" >/etc/nginx/conf.d/10-ihub-site.conf
  echo "ihub: HTTPS for $domain"
else
  cp "$src/site-http.conf" /etc/nginx/conf.d/10-ihub-site.conf
  echo "ihub: HTTP only (no certificate yet)"
fi
exec /docker-entrypoint.sh "$@"
