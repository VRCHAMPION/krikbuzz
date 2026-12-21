# Development image: runs the Vite dev server. `src/` is bind-mounted by compose.yaml.
FROM node:24-alpine

WORKDIR /app

# Optional: trust extra CA certificates (see backend/Dockerfile). Place *.crt in frontend/certs/.
COPY certs/ /tmp/certs/
COPY package.json package-lock.json ./
RUN cat /tmp/certs/*.crt > /tmp/extra-ca.pem 2>/dev/null; \
    if [ -s /tmp/extra-ca.pem ]; then export NODE_EXTRA_CA_CERTS=/tmp/extra-ca.pem; fi; \
    npm ci

COPY --chown=node:node . .
RUN chown -R node:node /app

USER node
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]
