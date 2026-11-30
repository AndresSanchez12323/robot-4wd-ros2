FROM python:3.12-slim
WORKDIR /app
COPY --chmod=0755 comun /app/comun
COPY --chmod=0755 vlm /app/vlm
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
USER nobody
EXPOSE 8080
CMD ["python3", "-u", "vlm/app.py"]
