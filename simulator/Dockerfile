# Purpose: Build the Python 3.12 sensor simulator container.
# Depends on: simulator/requirements.txt and simulator/simulator.py.
# Called by: the simulator service in docker-compose.yml.

FROM python:3.12-slim

# Keep simulator files in their own simple working folder.
WORKDIR /app/simulator

# Install the declared simulator requirements (the simulator currently uses only Python).
COPY simulator/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the script from the repository root build context into the image.
COPY simulator/simulator.py ./simulator.py

# Post sensor readings until the container is stopped.
CMD ["python", "simulator.py"]
