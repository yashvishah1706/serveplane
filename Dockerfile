FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY dock dock
USER 1000
CMD ["uvicorn", "dock.api:from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
