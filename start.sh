#!/bin/bash
# Startet virtuellen Desktop (Xvfb + Fluxbox), VNC, noVNC-Webzugang und den Bot.
cd /home/container || exit 1
export HOME=/home/container
export DISPLAY=:1
RES="${SCREEN_RES:-1600x900}"

mkdir -p .vnc chrome-profile screenshots
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1 2>/dev/null
rm -f chrome-profile/SingletonLock chrome-profile/SingletonSocket chrome-profile/SingletonCookie 2>/dev/null

Xvfb :1 -screen 0 "${RES}x24" -nolisten tcp >/dev/null 2>&1 &
for i in $(seq 1 50); do [ -e /tmp/.X11-unix/X1 ] && break; sleep 0.1; done
fluxbox >/dev/null 2>&1 &

x11vnc -storepasswd "${VNC_PASSWORD}" .vnc/passwd >/dev/null 2>&1
x11vnc -display :1 -rfbauth .vnc/passwd -forever -shared -localhost -rfbport 5901 \
       -noxdamage -quiet -bg -o .vnc/x11vnc.log
websockify --web /usr/share/novnc "0.0.0.0:${SERVER_PORT}" localhost:5901 > .vnc/websockify.log 2>&1 &
sleep 1

echo "noVNC bereit: http://<Server-IP>:${SERVER_PORT}/vnc.html?autoconnect=1&resize=scale"
exec /opt/venv/bin/python -u bot.py
