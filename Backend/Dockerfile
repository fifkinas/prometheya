# The official slim Python image
FROM python:3.11-slim

RUN apt-get update && apt-get install -y postgresql-client && rm -rf /var/lib/apt/lists/*

# System dependencies (tzdata is what makes ZoneInfo and local time work)
RUN apt-get update && apt-get install -y tzdata && rm -rf /var/lib/apt/lists/*
ENV TZ=Europe/Kyiv

# Working directory
WORKDIR /app

# PYTHONPATH is what keeps `from core...` and `from api...` resolving
ENV PYTHONPATH=/app

# Dependencies first, so a code change does not rebuild this layer
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Then the backend source
COPY . .

# The migration script has to be executable (git does not keep +x on Windows).
RUN chmod +x /app/prestart.sh

# The port FastAPI listens on
EXPOSE 8000

# Migrations are applied before the server starts.
ENTRYPOINT ["/app/prestart.sh"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]