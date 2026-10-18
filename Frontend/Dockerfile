# ==========================================
# Stage 1: build
# ==========================================
# Keep this major in step with Frontend/.nvmrc, which CI reads. It said 20 here
# while package.json declares Node 22+; the image built anyway only because jsdom
# -- the dependency that actually needs 22 -- is a test dependency and a
# production build never loads it. That is luck, not a contract.
FROM node:24-alpine as build-stage

WORKDIR /app

# Cache the dependency layers. .npmrc comes along on purpose: it carries
# engine-strict, so a wrong base image fails here with "unsupported engine"
# instead of building on a runtime the project says it does not support.
COPY package.json package-lock.json .npmrc ./

# npm ci rather than npm install: faster, and reproducible from the lockfile
RUN npm ci

# Then the source, and build
COPY . .
# The site's version (docs/ci.md, "The site's version"), baked into the bundle
# for the line at the bottom of the panel; a local build says `dev`.
ARG VITE_APP_VERSION=dev
ARG VITE_APP_BUILT_AT=
ENV VITE_APP_VERSION=${VITE_APP_VERSION} VITE_APP_BUILT_AT=${VITE_APP_BUILT_AT}
RUN npm run build

# ==========================================
# Stage 2: serve the static build
# ==========================================
FROM nginx:stable-alpine

# The Vite build goes into nginx's document root
COPY --from=build-stage /app/dist /usr/share/nginx/html

# The source maps stay behind («M2-20b», 03.10.2026): they are for the Sentry
# upload at build time, and a map in the docroot hands anybody the source.
# The service worker never precaches them (vite.config.ts, globPatterns).
RUN find /usr/share/nginx/html -name '*.map' -delete

# Our own config, so client-side routing works (React Router)
COPY nginx.conf /etc/nginx/conf.d/default.conf

# The TLS server is staged OUTSIDE conf.d: start-nginx.sh enables it at boot
# only when the Let's Encrypt certificate exists (nginx refuses to start on a
# missing certificate file, which would kill the plain-http LAN path too).
COPY nginx-ssl.conf /etc/nginx/ssl-available/nginx-ssl.conf
COPY start-nginx.sh /usr/local/bin/start-nginx.sh
RUN chmod +x /usr/local/bin/start-nginx.sh

EXPOSE 80 443

CMD ["/usr/local/bin/start-nginx.sh"]