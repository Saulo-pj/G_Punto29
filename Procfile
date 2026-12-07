web: gunicorn --bind 0.0.0.0:${PORT:-8000} --worker-class gthread --threads 8 --timeout 60 app:app
