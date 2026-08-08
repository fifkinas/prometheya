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
RUN npm run build

# ==========================================
# Stage 2: serve the static build
# ==========================================
FROM nginx:stable-alpine

# The Vite build goes into nginx's document root
COPY --from=build-stage /app/dist /usr/share/nginx/html

# Our own config, so client-side routing works (React Router)
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]