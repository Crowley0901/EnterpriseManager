FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 ops \
    && mkdir /app/data && chown ops:ops /app/data
COPY ops ./ops
COPY static ./static
USER ops
ENV EM_DB=/app/data/operations.db
EXPOSE 8000
CMD ["uvicorn","ops.api:create_app","--factory","--host","0.0.0.0","--port","8000"]
