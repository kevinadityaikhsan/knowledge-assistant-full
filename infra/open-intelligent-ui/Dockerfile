FROM python:3.13.16-slim-trixie AS upstream
COPY fetch_source.py /fetch_source.py
RUN python /fetch_source.py /upstream

FROM node:24.12.0-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY --from=upstream /upstream/ ./
COPY src ./src
COPY tsconfig.json ./
RUN npm run build

FROM node:24.12.0-bookworm-slim
WORKDIR /app
COPY package.json package-lock.json ./
ENV SKILLS_DIR=/app/skills NODE_ENV=production
RUN npm ci --omit=dev
COPY --from=build /app/dist ./dist
COPY --from=build /app/skills ./skills
COPY --from=build /app/LICENSE.upstream ./LICENSE.upstream
USER node
EXPOSE 3100
CMD ["node", "dist/index.js"]
