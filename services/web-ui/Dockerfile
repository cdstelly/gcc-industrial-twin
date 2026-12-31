FROM nginx:1.27-alpine

RUN apk add --no-cache curl \
    && mkdir -p /usr/share/nginx/html/vendor /etc/nginx/templates \
    && curl -fsSL https://cdn.jsdelivr.net/npm/three@0.164.1/build/three.module.min.js -o /usr/share/nginx/html/vendor/three.module.min.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/three@0.164.1/examples/jsm/controls/OrbitControls.js -o /usr/share/nginx/html/vendor/OrbitControls.js \
    && sed -i "s|'three'|'/vendor/three.module.min.js'|g" /usr/share/nginx/html/vendor/OrbitControls.js

ENV NGINX_PORT=80 \
    COSIM_UPSTREAM=cosim-orchestrator:8090 \
    OT_UPSTREAM=ot-gateway:8095 \
    MCP_UPSTREAM=twin-mcp:8096 \
    NGINX_ENVSUBST_FILTER="^(NGINX_PORT|COSIM_UPSTREAM|OT_UPSTREAM|MCP_UPSTREAM)$"

COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY static /usr/share/nginx/html

EXPOSE 80 8080
