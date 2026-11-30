FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EDGAR_LOCAL_DATA_DIR=/data/edgar \
    MCP_TRANSPORT=http \
    PORT=8000

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY tools.py analysis.py research.py screen.py ratios.py owners.py changes.py workbook.py pack.py multiples.py quarters.py ask.py server.py ./

# Run as a user without root; the edgartools cache lives in /data.
RUN useradd --create-home --uid 10001 app && mkdir -p /data/edgar && chown -R app /data
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health', timeout=4)"

# One process: the SEC rate limit (8 requests a second) is enforced inside it.
# More processes or instances would each get 8 and could together exceed the SEC's 10.
CMD ["python", "server.py", "--transport", "http"]
