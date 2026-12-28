FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY capacity.py library.py displays.py inquiries.py operations.py ./
COPY staff.py staff.html staff.css staff.js ./
COPY security.py security.html security.css security.js ./
COPY operations.html operations.css operations.js ./
COPY inbox.html inbox.css inbox.js removal.js senders.js ./
COPY library.html library.css library.js venue.html venue.css venue.js displays.html displays.css displays.js ./
COPY invites.py inventory.py accounts.py pairing.py app.py slides.py media.py business.py links.py index.html style.css ui.js studio.js ./
COPY roku ./roku
COPY brand ./brand
ENV PILOT_DIR=/pilot-data
CMD ["sh","-c","exec python -m uvicorn app:build --factory --host 0.0.0.0 --port ${PORT:-8787} --no-access-log"]
