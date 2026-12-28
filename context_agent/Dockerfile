# Self-hosting next to our compose stack. On Vercel this file is not used.

FROM node:24-slim AS build
WORKDIR /app
ENV EVE_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY tsconfig.json ./
COPY agent ./agent
# The agent has no sandbox tools, so there is no sandbox to prepare.
RUN npx eve build --skip-sandbox-prewarm
# `eve start` needs the runtime packages but not TypeScript.
RUN npm prune --omit=dev

FROM node:24-slim
WORKDIR /app
ENV NODE_ENV=production EVE_TELEMETRY_DISABLED=1
# Eve keeps its running sessions in .eve, so that folder must be writable for the user.
RUN mkdir .eve && chown node:node .eve
COPY --from=build /app/package.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/agent ./agent
COPY --from=build /app/.output ./.output
USER node
EXPOSE 2000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s \
  CMD ["node", "-e", "fetch('http://127.0.0.1:2000/eve/v1/health').then((r) => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "node_modules/eve/bin/eve.js", "start", "--host", "0.0.0.0", "--port", "2000"]
