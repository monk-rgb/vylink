from app import app

# WSGI entry point for gunicorn / Render / any Python host: `gunicorn app:app`.
application = app
