# Start from a small Linux system that already has Python 3.15
FROM python:3.15-slim

# Install Xvfb (the fake screen), tini (the PID 1 helper),
# x11vnc (the screen sharer), and noVNC + websockify (the browser viewer)
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb tini x11vnc novnc websockify \
    && rm -rf /var/lib/apt/lists/*

# Work inside a folder called /app in the container
WORKDIR /app

# Copy the package list first, then install Patchright
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Download Babu's Chromium plus the Linux libraries it needs to run
RUN python -m patchright install --with-deps chromium

# Copy the rest of Babu's code in
COPY . .

# Allow start.sh to be run as a program
RUN chmod +x start.sh

# Start tini first so it becomes PID 1 and passes signals along
ENTRYPOINT ["tini", "--"]

# When the container starts: run the start-up to-do list in start.sh
CMD ["./start.sh"]
