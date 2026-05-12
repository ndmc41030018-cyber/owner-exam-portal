# Exam Portal

A small Python web app for running timed multiple-choice exams from a Word `.docx`
file. It supports one question per page, question navigation in any order, a
90-minute timer, voluntary submit before completion, auto-submit, SQLite
submission records, CSV export, and Gmail SMTP result emails.

## Run locally

```powershell
cd C:\Users\visit\exam-portal
uv run python app\server.py
```

If `uv` is not installed, use:

```powershell
python app\server.py
```

Then open `http://127.0.0.1:8000`.

## Deploy

Deployment settings are included for both DigitalOcean App Platform and Vercel.
See `DEPLOYMENT.md` for required environment variables and storage warnings.

## Required environment variables for email/admin

```powershell
$env:ADMIN_PASSWORD="change-this"
$env:SMTP_USERNAME="pharmacy9118@gmail.com"
$env:SMTP_PASSWORD="your-gmail-app-password"
$env:SMTP_FROM="pharmacy9118@gmail.com"
```

Gmail requires an App Password for SMTP. Do not use your regular Gmail password.

## Word file format

Use numbered questions and lettered choices:

```text
1. Question text
A. Choice one
B. Choice two
C. Choice three
D. Choice four
```

Make the correct choice bold in Word. Images inside questions or choices are
extracted and shown in the exam.

## Test integrity controls

During the exam, the app disables text selection, copy, cut, context menus, and
common copy/print/save shortcuts. If a test taker changes tabs or hides the test
window, the app saves the current answer and submits the exam immediately.

Browsers do not allow a website to literally block tab switching, so immediate
submission is the enforcement mechanism.
