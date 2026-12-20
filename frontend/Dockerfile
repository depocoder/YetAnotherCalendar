# The static bundle is identical for both target architectures.
FROM --platform=$BUILDPLATFORM node:24.24.0-alpine AS node-build

WORKDIR /app
COPY package*.json /app/

RUN npm ci --include=dev --fetch-retries=5 --fetch-retry-mintimeout=20000 --fetch-retry-maxtimeout=120000 --fetch-timeout=600000
COPY . /app

RUN npm run build


FROM node-build AS dev-run
CMD ["npm", "run", "start"]


FROM nginx:1.30.9-alpine AS prod-run

COPY --from=node-build /app/build /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
