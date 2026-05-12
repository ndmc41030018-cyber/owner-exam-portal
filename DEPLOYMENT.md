# Deployment Notes

The app is ready to run online on any host that supports Python or Docker with a
persistent disk. The database, uploaded Word files, and extracted images must be
kept on persistent storage.

## DigitalOcean App Platform

This repository includes:

- `.github/workflows/deploy-digitalocean.yml`
- `.do/app.yaml`

The workflow is named `DigitalOcean App Platform deployment` and uses
`digitalocean/app_action/deploy@v2.0.11`.

Add these GitHub repository secrets before running the workflow:

```text
DIGITALOCEAN_ACCESS_TOKEN
DIGITALOCEAN_APP_NAME
ADMIN_PASSWORD
SECRET_KEY
BASE_URL
SMTP_USERNAME
SMTP_PASSWORD
SMTP_FROM
```

Use these values:

```text
DIGITALOCEAN_APP_NAME=exam-portal
SMTP_USERNAME=pharmacy9118@gmail.com
SMTP_FROM=pharmacy9118@gmail.com
```

`SMTP_PASSWORD` must be a Gmail App Password, not the normal Gmail password.

After the first deployment, set `BASE_URL` to the public App Platform URL, then
rerun the workflow. This lets result emails render uploaded question images with
absolute URLs.

Important: DigitalOcean App Platform local filesystem storage is ephemeral and
does not support persistent volumes. With the current SQLite/file-upload version,
exam data can be lost after redeployments or container replacement. For real
exams, migrate storage to a DigitalOcean Managed Database and Spaces, or deploy
on a host with a persistent disk.

## Vercel

This repository also includes Vercel deployment settings:

- `api/index.py`
- `vercel.json`
- `.vercelignore`
- `.python-version`

Vercel will route all paths to the Python function in `api/index.py`, which
reuses the existing exam portal request handler.

Set these Vercel environment variables:

```text
ADMIN_PASSWORD
SECRET_KEY
BASE_URL
SMTP_USERNAME=pharmacy9118@gmail.com
SMTP_PASSWORD=your-gmail-app-password
SMTP_FROM=pharmacy9118@gmail.com
```

After the first deployment, set `BASE_URL` to the public Vercel URL, then
redeploy.

Important: Vercel Functions have a read-only project filesystem and only allow
writes to `/tmp`. This configuration stores SQLite data, uploaded Word files,
and extracted images in `/tmp`, which is temporary and can disappear between
function instances or deployments. This makes Vercel acceptable for demos and
testing, but not for a real exam unless storage is migrated to external services
such as Vercel Postgres/Neon/Supabase for data and Vercel Blob/S3/Spaces for
files.

## Required production settings

Set these environment variables on the host:

```text
ADMIN_PASSWORD=use-a-strong-password
SECRET_KEY=use-a-long-random-secret
HOST=0.0.0.0
PORT=8000
BASE_URL=https://your-public-url

SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=pharmacy9118@gmail.com
SMTP_PASSWORD=your-gmail-app-password
SMTP_FROM=pharmacy9118@gmail.com

DATA_DIR=/data
UPLOAD_DIR=/data/uploads
DB_PATH=/data/exam_portal.sqlite3
```

For Gmail SMTP, enable two-step verification on the Gmail account and create a
Gmail App Password. Use the App Password as `SMTP_PASSWORD`.

## Docker

```bash
docker build -t exam-portal .
docker run -p 8000:8000 --env-file .env -v exam-portal-data:/data exam-portal
```

Open the public URL for test takers. Open `/admin` for the admin dashboard.
