# The files Let's Encrypt fetches over plain HTTP to check this server owns its name
# (the HTTP-01 challenge). certbot writes them; Nginx only reads them.
location ^~ /.well-known/acme-challenge/ {
    root /var/www/acme;
    default_type text/plain;
    try_files $uri =404;
}
