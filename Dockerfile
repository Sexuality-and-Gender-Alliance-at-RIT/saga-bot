FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --shell /bin/bash botuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY utils.py .
COPY cogs/ ./cogs/

RUN mkdir -p /app/data && chown -R botuser:botuser /app
USER botuser

CMD ["python", "main.py"]