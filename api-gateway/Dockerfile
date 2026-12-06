FROM nginxinc/nginx-unprivileged:1.29-alpine
USER 0:0
RUN apk upgrade --no-cache
USER 101:101
COPY api-gateway/nginx.conf /etc/nginx/conf.d/default.conf
COPY frontend/ /usr/share/nginx/html/
