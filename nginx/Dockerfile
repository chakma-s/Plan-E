FROM nginx:1.27-alpine

COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/nginx.tls.conf /etc/nginx/nginx.tls.conf
COPY nginx/conf.d /etc/nginx/conf.d
COPY nginx/docker-entrypoint-tls.sh /docker-entrypoint.d/40-enable-tls.sh
RUN chmod +x /docker-entrypoint.d/40-enable-tls.sh

# Copy all static web portals & shared brand assets into Nginx doc root
COPY web_portal/index.html /usr/share/nginx/html/index.html
COPY web_portal/consumer /usr/share/nginx/html/consumer
COPY web_portal/vendor /usr/share/nginx/html/vendor
COPY web_portal/admin /usr/share/nginx/html/admin
COPY web_portal/assets /usr/share/nginx/html/assets

EXPOSE 80 443

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1/nginx-health"]

CMD ["nginx", "-g", "daemon off;"]
