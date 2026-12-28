FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY gallery.py main.py channel.zip upgrade.py backup_tool.py release_check.py ./
COPY pilot ./pilot
ENV FRAME_DIR=/data
CMD ["sh","-c","exec python -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8787} --no-access-log"]
