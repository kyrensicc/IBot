FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Chromium + all its OS-level dependencies
RUN playwright install --with-deps chromium

COPY . .

CMD ["python", "bot.py"]
