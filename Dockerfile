FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && install -d -o nobody -g nogroup /data
COPY encadence encadence
USER nobody
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 LISTEN_HOST=0.0.0.0 DB_PATH=/data/console.db
VOLUME /data
EXPOSE 8780
HEALTHCHECK --interval=30s --timeout=4s --start-period=5s --start-interval=1s CMD python -c "from urllib.request import urlopen as u; u('http://127.0.0.1:8780/health', timeout=2)"
ENTRYPOINT ["python", "-m", "encadence"]
CMD ["serve"]
