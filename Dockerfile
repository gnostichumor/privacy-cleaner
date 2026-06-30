FROM mcr.microsoft.com/playwright/python:v1.61.0-noble

# The Noble Playwright image ships a non-root user "pwuser" at UID/GID 1001;
# reuse it rather than creating a conflicting appuser at the same UID.

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN playwright install --with-deps chromium

COPY . .

RUN mkdir -p screenshots && chown -R pwuser:pwuser /app

USER pwuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
