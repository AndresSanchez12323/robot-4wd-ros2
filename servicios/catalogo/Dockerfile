FROM python:3.12-slim
WORKDIR /app
COPY --chmod=0755 comun /app/comun
COPY --chmod=0755 catalogo /app/catalogo
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
ENTRYPOINT ["/app/catalogo/entrada.sh"]
