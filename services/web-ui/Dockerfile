FROM nginx:1.27-alpine

RUN apk add --no-cache curl \
    && mkdir -p /usr/share/nginx/html/vendor \
    && curl -fsSL https://cdn.jsdelivr.net/npm/three@0.164.1/build/three.module.min.js -o /usr/share/nginx/html/vendor/three.module.min.js \
    && curl -fsSL https://cdn.jsdelivr.net/npm/three@0.164.1/examples/jsm/controls/OrbitControls.js -o /usr/share/nginx/html/vendor/OrbitControls.js \
    && sed -i "s|'three'|'/vendor/three.module.min.js'|g" /usr/share/nginx/html/vendor/OrbitControls.js

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY static /usr/share/nginx/html

EXPOSE 80
