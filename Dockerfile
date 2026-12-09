FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# ffmpeg: 3D karuseldagi tuval uchishi MP4 (GPU/OpenGL kerak emas — kadrlar oldindan render qilingan)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Sayt yo'q — faqat bot jarayoni (long-polling).
CMD ["python", "run.py"]
