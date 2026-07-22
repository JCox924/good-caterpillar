FROM debian:bullseye-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive

# Install system dependencies, python3-pip, and Coral libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    gnupg \
    libusb-1.0-0 \
    python3 \
    python3-pip \
    python3-setuptools \
 && mkdir -p /usr/share/keyrings \
 && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
    | gpg --dearmor -o /usr/share/keyrings/coral-edgetpu.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/coral-edgetpu.gpg] https://packages.cloud.google.com/apt coral-edgetpu-stable main" \
    > /etc/apt/sources.list.d/coral-edgetpu.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
    libedgetpu1-std \
    python3-pycoral \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python requirements
RUN pip3 install --no-cache-dir \
    "numpy<2" \
    "flask" \
    "gunicorn" \
    "requests" \
    "pillow" \
    "opencv-python-headless" \
    "azure-storage-blob"

# On-disk working dir for recorded clips (NOT a tmpfs/RAM path).
RUN mkdir -p /app/clips

COPY . .

RUN echo "alias chmod_apex='chmod 666 ../dev/apex_0'" >> ~/.bashrc

# Ensure the app has permission to the device node on startup
CMD chmod 666 /dev/apex_0 && python3 -m gunicorn --bind 0.0.0.0:8080 --workers 1 --threads 4 --timeout 0 app:app
