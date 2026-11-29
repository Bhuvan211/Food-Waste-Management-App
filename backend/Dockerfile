# Purpose: Build the Python 3.12 image used by the API and Redis worker.
# Depends on: backend/requirements.txt and the backend Python modules.
# Called by: backend and worker services in docker-compose.yml.

FROM python:3.12-slim

# Use one predictable working folder for API and worker imports.
WORKDIR /app/backend

# Install only the backend's declared runtime packages.
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy server code, frontend assets, and the unittest suite into the image.
COPY backend/ ./
COPY frontend/ /app/frontend/
COPY tests/ /app/tests/

# Start the web server unless Compose overrides the command for the worker.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
