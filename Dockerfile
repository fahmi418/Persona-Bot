FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY engine ./engine
EXPOSE 8000
# Railway dan sejenisnya memberi port lewat PORT
CMD ["sh", "-c", "exec uvicorn engine.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
