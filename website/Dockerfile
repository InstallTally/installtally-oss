FROM node:24-bookworm-slim AS build
WORKDIR /site
COPY package.json package-lock.json ./
RUN npm ci
COPY src ./src
COPY static ./static
COPY scripts ./scripts
COPY tests ./tests
COPY vite.config.js jsconfig.json site-config.mjs Caddyfile.template ./
ARG PUBLIC_SITE_URL=https://installtally.com
ARG PUBLIC_API_ORIGIN=https://api.installtally.com
ENV SITE_RELEASE=true PUBLIC_SITE_URL=$PUBLIC_SITE_URL PUBLIC_API_ORIGIN=$PUBLIC_API_ORIGIN
RUN npm run check && npm run build && npm test && node scripts/render-caddy.mjs

FROM caddy:2-alpine
RUN mkdir -p /config /data /srv && chown -R 10001:10001 /config /data /srv
COPY --from=build /site/build /srv
COPY --from=build /site/Caddyfile.generated /etc/caddy/Caddyfile
ENV PORT=8080
USER 10001:10001
EXPOSE 8080
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
