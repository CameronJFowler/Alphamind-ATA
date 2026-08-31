FROM python:3.10-slim

WORKDIR /app

ENV STREAMLIT_SERVER_HEADLESS=true
ENV STREAMLIT_BROWSER_GATHERUSAGESTATS=false

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run streamlit directly through python to bypass PATH issues
CMD python -m streamlit run main.py --server.port=${PORT:-8080} --server.address=0.0.0.0