@echo off
rem CineLog over HTTPS on this laptop (NFR-06). Website + API on https://localhost:8443
cd /d %~dp0
if not exist .venv\Scripts\activate.bat ( echo Run start_site.bat once first to set up the environment. & pause & exit /b 1 )
call .venv\Scripts\activate.bat
pip install -q cryptography
if not exist certs\dev-cert.pem python -m scripts.make_dev_cert
set SERVE_FRONTEND=1
set FRONTEND_URL=https://localhost:8443
set COOKIE_SECURE=true
set FORCE_HTTPS=true
set GOOGLE_REDIRECT_URI=https://localhost:8443/api/auth/google/callback
echo Open https://localhost:8443  (the browser warns once: the certificate is self-signed)
uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8443 --ssl-certfile certs\dev-cert.pem --ssl-keyfile certs\dev-key.pem
