FROM node:22-alpine AS build
WORKDIR /usr/src/app

# Client-side AES secrets for CreateStation, baked in at build time. They must equal
# AES_KEY/AES_IV in server.env. Provide them either in the untracked file
# data_visualization_next/.env.production.local (VITE_SECRET_KEY=..., VITE_SECRET_IV=...)
# or as build args. No defaults on purpose: a placeholder would silently break encryption.
ARG VITE_SECRET_KEY
ARG VITE_SECRET_IV

COPY ./data_visualization_next/package.json ./data_visualization_next/package-lock.json ./
RUN npm ci

COPY ./data_visualization_next ./
RUN for v in VITE_SECRET_KEY VITE_SECRET_IV; do \
      if [ -z "$(printenv $v)" ] && ! grep -qs "^$v=." .env .env.production .env.local .env.production.local; then \
        echo "ERROR: $v is not set (see comment in nginx/Dockerfile)" >&2; exit 1; \
      fi; \
    done \
 && npm run build

FROM nginx:stable-alpine
COPY --from=build /usr/src/app/dist ./usr/share/nginx/html/view
# Same-origin API: nginx proxies /api, so no host-specific URL is baked into the image.
RUN printf 'const config = {\n  "baseUrl": "",\n  "apiUrl": "/api"\n}\n' > /usr/share/nginx/html/view/config.js
COPY ./templates/en ./usr/share/nginx/html
COPY ./templates/en ./usr/share/nginx/html/en
COPY ./templates/de ./usr/share/nginx/html/de
COPY ./templates/redoc ./usr/share/nginx/html/doc
COPY ./templates/upload ./usr/share/nginx/html/upload

RUN rm /etc/nginx/conf.d/default.conf
COPY /prod.conf /etc/nginx/conf.d
