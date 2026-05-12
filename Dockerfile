FROM python:3.12-slim

WORKDIR /app

COPY . .

ENV HOST=0.0.0.0
ENV PORT=8000
ENV DATA_DIR=/data
ENV UPLOAD_DIR=/data/uploads
ENV DB_PATH=/data/exam_portal.sqlite3

EXPOSE 8000

CMD ["python", "app/server.py"]
