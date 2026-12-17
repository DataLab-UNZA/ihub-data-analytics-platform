# What the app's server does (included by site-http.conf and site-https.conf; see
# common.conf). Server-level settings first, then the locations.

access_log /dev/stdout ihub_json;
error_log /dev/stderr warn;
error_log /var/log/ihub-edge/error.log warn;

# Docker's DNS, re-asked every 10 s, so a redeployed web container is found at its new address.
resolver 127.0.0.11 valid=10s ipv6=off;
set $web http://web:8080;

# Slow clients (slowloris) are cut off instead of holding connections open.
client_header_timeout 10s;
client_body_timeout 15s;
send_timeout 15s;
keepalive_timeout 15s;
reset_timedout_connection on;
client_header_buffer_size 4k;
large_client_header_buffers 4 16k;
# Profile photos are at most 2 MB (ihub.auth.profile); leave room for the form around them.
client_max_body_size 5m;

limit_conn ihub_conn 50;
limit_conn_status 429;
limit_req zone=ihub_pages burst=80 nodelay;
limit_req_status 429;
limit_req_log_level warn;

# The web app sends these four too (web/src/lib/security-headers.js, for hosts without
# Nginx); hide its copies so each header is sent once, also on Nginx's own error pages.
# Its Content-Security-Policy and Cross-Origin-* headers pass through unchanged.
proxy_hide_header X-Content-Type-Options;
proxy_hide_header X-Frame-Options;
proxy_hide_header Referrer-Policy;
proxy_hide_header Permissions-Policy;
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Referrer-Policy strict-origin-when-cross-origin always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
add_header X-Request-ID $request_id always;

# Only the methods the web app uses.
if ($request_method !~ ^(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)$) {
    return 405;
}

proxy_http_version 1.1;
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
# The web app marks sign-in cookies Secure only when this says https.
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header X-Request-ID $request_id;
proxy_connect_timeout 5s;
proxy_send_timeout 60s;
proxy_read_timeout 120s;

location = /nginx-health {
    access_log off;
    return 200 "ok\n";
}

location / {
    proxy_pass $web;
}

# The API is reached by the web app inside the stack, never from outside.
location ^~ /api/ {
    return 404;
}

# Probes for files no iHub page has: hidden files (.env, .git) and other platforms' scripts.
location ~ /\.(?!well-known/) {
    access_log off;
    return 404;
}
location ~* \.(?:php\d?|aspx?|jsp|cgi|env|sql|bak|ini|log)$ {
    access_log off;
    return 404;
}

# Requests that make the API read the whole mart or a file.
location ^~ /export/ {
    limit_req zone=ihub_heavy burst=10 nodelay;
    proxy_pass $web;
}
location ^~ /bff/explore/ {
    limit_req zone=ihub_heavy burst=10 nodelay;
    proxy_pass $web;
}
location ^~ /bff/reporting/export {
    limit_req zone=ihub_heavy burst=10 nodelay;
    proxy_pass $web;
}
# A publication's PDF, read for its details and never kept (ADR-027): at most 20 MB.
location = /bff/reporting/pdf-details {
    limit_req zone=ihub_heavy burst=10 nodelay;
    client_max_body_size 21m;
    proxy_pass $web;
}

location /auth/ {
    limit_req zone=ihub_sign_in burst=20 nodelay;
    proxy_pass $web;
}
