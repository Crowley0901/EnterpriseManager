FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m demo && mkdir /data && chown demo /data
COPY . .
ENV ENTERPRISE_DB=/data/enterprise.db
USER demo
EXPOSE 8000
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","8000"]
