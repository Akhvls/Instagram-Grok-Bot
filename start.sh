#!/bin/sh
# Babu's start-up to-do list inside the container.

# 1. Turn on the hidden screen, number 99
Xvfb :99 -screen 0 1280x1024x24 -nolisten tcp &
export DISPLAY=:99

# 2. Wait until screen 99 is ready (gives up after about 10 seconds)
for i in $(seq 1 50); do
    [ -e /tmp/.X11-unix/X99 ] && break
    sleep 0.2
done

# 3. Share screen 99 at door 5900, only for programs inside this container
x11vnc -display :99 -rfbport 5900 -localhost -forever -shared -nopw -quiet &

# 4. Serve the viewer page at door 6080, and translate to door 5900
websockify --web /usr/share/novnc 6080 localhost:5900 &

# 5. Remove browser profile locks left by a previous container.
#    No Chromium runs in this new container yet, so any lock here is stale.
#    Only run one Babu container per set of volumes at a time.
find bot-profile instagram/modes/tools/sites-profile -maxdepth 2 -name 'Singleton*' -print -delete 2>/dev/null

# 6. Run Babu on screen 99
exec python main.py
