# ==========================================
# Этап 1: Сборка проекта (Build Stage)
# ==========================================
FROM node:20-alpine as build-stage

WORKDIR /app

# Кешуємо шари залежностей
COPY package.json package-lock.json ./

# Оптимізація: використовуємо npm ci замість npm install для швидкої та детермінованої збірки
RUN npm ci

# Копіюємо код та збираємо проект
COPY . .
RUN npm run build

# ==========================================
# Этап 2: Раздача статики (Production Stage)
# ==========================================
FROM nginx:stable-alpine

# Копіюємо білд Vite в Nginx
COPY --from=build-stage /app/dist /usr/share/nginx/html

# Замінюємо конфіг для коректної роботи React Router
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]