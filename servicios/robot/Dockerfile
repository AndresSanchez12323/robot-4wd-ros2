FROM python:3.12-slim
RUN pip install --no-cache-dir pillow==11.1.0
WORKDIR /app
COPY --chmod=0755 comun /app/comun
COPY --chmod=0755 robot /app/robot
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
USER nobody
EXPOSE 8080
CMD ["python3", "-u", "robot/app.py"]
