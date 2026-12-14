FROM node:22-alpine AS build
RUN mkdir -p /usr/src/app
WORKDIR /usr/src/app
COPY ./data_visualization/package.json ./data_visualization/package-lock.json /usr/src/app/

RUN npm ci --legacy-peer-deps

COPY ./data_visualization /usr/src/app
RUN npm run build

FROM nginx:stable-alpine
COPY --from=build /usr/src/app/build ./usr/share/nginx/html/view
COPY ./templates/en ./usr/share/nginx/html
COPY ./templates/en ./usr/share/nginx/html/en
COPY ./templates/de ./usr/share/nginx/html/de
COPY ./templates/redoc ./usr/share/nginx/html/doc
COPY ./templates/upload ./usr/share/nginx/html/upload

RUN rm /etc/nginx/conf.d/default.conf
COPY /prod.conf /etc/nginx/conf.d

