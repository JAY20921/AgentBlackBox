# AgentBlackBox web UI (Next.js standalone output). Build context: ./web
FROM node:24-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:24-alpine AS build
WORKDIR /app
# NEXT_PUBLIC_* values are inlined into the browser bundle at build time.
ARG NEXT_PUBLIC_ABB_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_ABB_API_URL=$NEXT_PUBLIC_ABB_API_URL \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:24-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S -g 10001 abb && adduser -S -u 10001 -G abb abb
COPY --from=build --chown=abb:abb /app/.next/standalone ./
COPY --from=build --chown=abb:abb /app/.next/static ./.next/static
COPY --from=build --chown=abb:abb /app/public ./public
USER abb
EXPOSE 3000
CMD ["node", "server.js"]
