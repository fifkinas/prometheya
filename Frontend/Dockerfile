# ==========================================
# Stage 1: build
# ==========================================
FROM node:20-alpine as build-stage

WORKDIR /app

# Cache the dependency layers
COPY package.json package-lock.json ./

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