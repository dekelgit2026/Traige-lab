FROM python:3.12-slim
WORKDIR /srv
RUN useradd -r -u 10001 triage
COPY services/triage/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/triage/app ./services/triage/app
COPY services/sources/ticketsrc ./services/sources/ticketsrc
COPY config ./config
COPY data ./data
COPY gui ./gui
ENV POLICY_PATH=/srv/config/policy.yaml DATA_DIR=/srv/data PYTHONPATH=/srv/services/triage:/srv/services/sources TICKETS_DIR=/srv/data/tickets
USER triage
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
