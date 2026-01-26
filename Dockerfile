# Use an official Python runtime as a parent image
# Python 3.11 is a good balance for Pi 5 (Bookworm uses 3.11 default)
FROM python:3.11-slim

# Set environment variables
# PREVENT Python from writing pyc files to disc
ENV PYTHONDONTWRITEBYTECODE=1
# PREVENT Python from buffering stdout and stderr
ENV PYTHONUNBUFFERED=1
# SET work directory
WORKDIR /app

# Install system dependencies
# build-essential: for compiling some python packages if needed
# curl: for healthchecks or downloading
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy only requirements/setup files first to leverage Docker cache
COPY pyproject.toml .
COPY README.md .
# If you had a requirements.txt, you'd copy it here. 
# Since we use pyproject.toml with pip install ., we copy that.

# Install dependencies
# We install the package in editable mode or just install dependencies
# Installing '.' installs dependencies defined in pyproject.toml
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir .

# Copy the rest of the application
COPY src/ src/

# Define volume for SQLite database persistence
VOLUME ["/app/data"]

# Set environment variable for DB location to use the volume
ENV DB_URL="sqlite+aiosqlite:////app/data/news_sentinel.db"

# Create directory for data
RUN mkdir -p /app/data

# Run the application
# Use shell form to allow variable expansion if needed, but python -m is preferred
CMD ["python", "-m", "src.main"]
