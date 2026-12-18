# Image for the iHub Next.js front end: the `web` container of deploy/vm/compose.yaml, behind
# Nginx. It calls the research API inside the stack (IHUB_API_URL) from the server only.
# Built from the web/ directory by .github/workflows/images.yml (ADR-034), or by
# deploy/vm/deploy.sh --build on the server. See docs/DEPLOYMENT.md.

# Node.js 24, the long-term release (20 is past its end of life and no longer gets fixes), pinned
# by digest so every build starts from the same bytes; Dependabot moves the digest when the image
# is rebuilt with fixes (.github/dependabot.yml).
FROM node:24-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS base

# 1. Install dependencies exactly as locked.
FROM base AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# 2. Build the standalone server (next.config.mjs sets output: 'standalone').
FROM base AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# 3. Run only the traced server files, as a non-root user.
FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=8080 \
    IHUB_API_URL=http://127.0.0.1:8000

COPY --from=builder --chown=node:node /app/public ./public
RUN mkdir .next && chown node:node .next
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static

USER node
EXPOSE 8080
CMD ["node", "server.js"]
