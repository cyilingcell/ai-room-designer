"""python -m uvicorn render_worker.entrypoint:app --host 127.0.0.1 --port 8091"""
from render_worker.service import create_worker_app
app = create_worker_app()
