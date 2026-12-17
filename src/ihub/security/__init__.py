"""Abuse protection inside the app (ADR-030): rate limits, client addresses, security events.

Nginx limits requests at the edge on the VM (M1), but Cloud Run has no Nginx and an edge
limit cannot see who is signed in, so the API keeps its own limits as well.

- :mod:`ihub.security.client_ip`: the real client address behind trusted proxies.
- :mod:`ihub.security.ratelimit`: a sliding-window limiter over a pluggable counter store.
- :mod:`ihub.security.events`: security events published to subscribers (logs, audit log).
- :mod:`ihub.security.policies`: the limits each route gets, as FastAPI dependencies.
- :mod:`ihub.security.factory`: builds all of the above from settings.
"""
