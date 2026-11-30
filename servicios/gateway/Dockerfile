FROM node:22-alpine
WORKDIR /app
COPY --chmod=0755 gateway/package.json gateway/package-lock.json ./
RUN npm ci --omit=dev
COPY --chmod=0755 gateway/index.js gateway/resolvers.js gateway/acceso.js gateway/crear-usuario.js gateway/pagina.html gateway/entrar.html ./
USER node
EXPOSE 4000
CMD ["node", "index.js"]
