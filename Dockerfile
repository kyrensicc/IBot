FROM python:3.11-slim

WORKDIR /app

# libatomic1 is required by Playwright's Node driver
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Chromium + all its OS-level dependencies
RUN playwright install --with-deps chromium

COPY . .

CMD ["python", "bot.py"]
