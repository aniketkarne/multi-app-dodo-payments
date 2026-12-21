# Multi-stage build for Dodo Payments Microservice
FROM python:3.11-slim-bookworm AS base

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    default-libmysqlclient-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create non-root user
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# Expose port
EXPOSE 8001

# Health check
# urlopen raises on any non-2xx, so a failing /health marks the container
# unhealthy instead of passing on a 500. Reads SERVICE_PORT so the probe
# follows the port the app is actually bound to.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('SERVICE_PORT','8001')+'/health', timeout=5)" || exit 1

# Run application
CMD ["python", "main.py"]

