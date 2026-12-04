FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1 CONTROL_URL=http://control:8000
RUN npm run build && npm prune --omit=dev
FROM node:22-alpine
WORKDIR /app
COPY --from=build --chown=node:node /app /app
USER node
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 CONTROL_URL=http://control:8000
CMD ["npm", "start"]
