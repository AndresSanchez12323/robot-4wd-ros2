FROM python:3.12-slim
WORKDIR /app
COPY --chmod=0755 comun /app/comun
COPY --chmod=0755 puente /app/puente
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
USER nobody
EXPOSE 8080
# En AWS corre app.py; en el Victus, el mismo contenedor corre agente.py (ver compose.victus.yaml).
CMD ["python3", "-u", "puente/app.py"]
