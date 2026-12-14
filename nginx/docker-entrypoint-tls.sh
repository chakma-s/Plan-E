#!/bin/sh
set -eu

if [ -f /etc/nginx/certs/fullchain.pem ] && [ -f /etc/nginx/certs/privkey.pem ]; then
    echo "TLS certificates detected at /etc/nginx/certs; activating HTTPS (443) + HTTP->HTTPS redirect."
    cp /etc/nginx/nginx.tls.conf /etc/nginx/nginx.conf
elif [ -f /etc/nginx/nginx.http.conf ]; then
    cp /etc/nginx/nginx.http.conf /etc/nginx/nginx.conf
fi
