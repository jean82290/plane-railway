# Plane on Railway

[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/deploy/plane-1?referralCode=NamAm4&utm_medium=integration&utm_source=template&utm_campaign=plane)

One-click Railway template for [Plane](https://github.com/makeplane/plane) Community Edition, the open-source project management tool (an alternative to Jira, Linear and Asana): work items, cycles, modules, pages, intake and published views.

![Plane running on Railway](assets/screenshot.png)

This repository wraps the **official, unmodified** Plane images (v1.5.1) with what Railway needs to run them. It is a community template and is not affiliated with Plane Software, Inc.

## Why this template

- **Email works on every Railway plan.** Railway blocks SMTP below the Pro plan, so invitations and sign-in codes never leave a normal Plane install. Paste a Resend, Postmark, Brevo or SendGrid API key into `MAIL_API_KEY` and Plane sends its email over HTTPS instead.
- **Nobody can claim your instance.** Your administrator is created on first boot from the email you enter, sign-ups are closed, and every secret is generated. Plane's `/god-mode/` setup page is never open to whoever finds the URL first.
- **Files in a Railway bucket.** Attachments, images and covers go straight from the browser to a private Railway bucket with signed URLs: no MinIO service to run, size or back up, and bucket egress is free.
- **Plane's real architecture.** Web, Space, Admin, Live, API, worker and scheduler run as separate Railway services from the official images, so each one restarts, scales and logs on its own.
- **Sized for Railway.** Celery and RabbitMQ would otherwise start one process per CPU of Railway's large hosts; here they are capped, so Plane idles at about 1.2 GB of RAM.

## Architecture

![Architecture](assets/architecture.png)

| Service | Image | Role |
|---|---|---|
| Plane | `makeplane/plane-proxy` | Public entry point (Caddy), the only service with a domain |
| Plane Web | `makeplane/plane-frontend` | Main web app |
| Plane Space | `makeplane/plane-space` | Published projects and pages, under `/spaces/` |
| Plane Admin | `makeplane/plane-admin` | Instance settings ("God mode"), under `/god-mode/` |
| Plane Live | `makeplane/plane-live` | Real-time collaborative editing, under `/live/` |
| Plane API | `makeplane/plane-backend` | Django API, migrations and first-boot setup |
| Plane Worker | `makeplane/plane-backend` | Celery worker (email, notifications, imports, exports, webhooks) |
| Plane Beat | `makeplane/plane-backend` | Celery scheduler |
| Postgres | Railway PostgreSQL | Main database |
| Redis | Railway Redis | Cache and real-time sync |
| RabbitMQ | `rabbitmq:3.13.6-management-alpine` | Task queue |
| Uploads | Railway bucket | Uploaded files and attachments |

Each Dockerfile in this repository is a pinned `FROM` of the official image. The backend adds start-up scripts (`backend/railway/`) and the proxy a Railway-aware Caddyfile.

## Deploy

1. Click **Deploy on Railway** and enter the email address you want to sign in with. Optionally paste an email API key into `MAIL_API_KEY` (see [Email](#email)).
2. Wait for every service to turn green (about five minutes the first time; the API runs Plane's database migrations).
3. Open the public URL of the **Plane** service and sign in with that email and the `ADMIN_PASSWORD` value from the **Plane API** service's **Variables** tab.
4. Create your workspace, then invite your team from the workspace settings.

The same account manages the instance at `/god-mode/`: Google or GitHub sign-in, AI features, and whether people can sign up without an invitation.

## Email

Set these on the **Plane API** service (the worker reads them from there) and redeploy:

| Variable | Example | Purpose |
|---|---|---|
| `MAIL_API_KEY` | `re_...` | API key of [Resend](https://resend.com), [Postmark](https://postmarkapp.com), [Brevo](https://www.brevo.com) or [SendGrid](https://sendgrid.com) |
| `MAIL_FROM` | `Plane <plane@yourdomain.com>` | Sender, on a domain you have verified with that provider |
| `MAIL_PROVIDER` | `resend` | Only needed if the provider can't be told from the key (`resend`, `postmark`, `brevo`, `sendgrid`) |

On start, the API marks email as configured in Plane (God mode shows "resend API (MAIL_API_KEY)" as the host), so invitations, sign-in codes, password resets and notifications go out through the provider. Use **God mode → Email → Send test email** to check it. Remove `MAIL_API_KEY` to turn it off again; on the Pro plan you can use plain SMTP from God mode instead.

Without any email setup, invited people can still join: they sign up at your URL with the invited address.

## Variables

Set on the **Plane API** service; the other services reference them.

| Variable | Default | Purpose |
|---|---|---|
| `ADMIN_EMAIL` | *(you provide it)* | Email of the instance administrator created on first boot |
| `ADMIN_PASSWORD` | generated | That administrator's password. Only used on first boot |
| `ADMIN_NAME` | `Admin` | Administrator's first name |
| `PLANE_VERSION` | `v1.5.1` | Official image tag for every Plane service |
| `ENABLE_SIGNUP` | `0` | `1` lets anyone sign up; `0` admits invited people only. Only read on first boot; change it later in God mode |
| `MAIL_API_KEY`, `MAIL_FROM`, `MAIL_PROVIDER` | empty | Email over HTTPS, see above |
| `SECRET_KEY` | generated | Django secret key. Don't change it once set |
| `LIVE_SERVER_SECRET_KEY` | generated | Shared secret between the API and the live server |
| `WEB_URL` | `https://<Plane domain>` | Public URL of the instance |
| `FILE_SIZE_LIMIT` | `52428800` | Maximum upload size, in bytes (50 MB) |
| `GUNICORN_WORKERS` | `1` | API processes; each adds about 150 MB of RAM |
| `CELERY_WORKER_CONCURRENCY` | `2` | Worker processes (set on **Plane Worker**) |

Database, Redis, RabbitMQ and bucket credentials are generated and wired with Railway reference variables.

## Cost

Measured on an idle deployment, the services use about 1.2 GB of RAM in total, roughly $12 a month of Railway usage. Expect $15 to $25 a month for a small team using it every day. Bucket storage costs $0.015 per GB-month, with free egress. The Hobby plan's $5 of included usage counts towards the total.

## Updating Plane

Set `PLANE_VERSION` on **Plane API** to a newer tag from [Plane's releases](https://github.com/makeplane/plane/releases), then redeploy the Plane services. Migrations run automatically when the API starts.

## Custom domain

Add the domain under **Settings → Networking** of the **Plane** service, then set `WEB_URL` and `CORS_ALLOWED_ORIGINS` on **Plane API** to `https://your.domain` and redeploy. The API adds the new domain to the bucket's CORS rule on start.

## Backups

Everything except uploaded files lives in Postgres: turn on backups for the Postgres volume in its **Backups** tab. Files live in the Uploads bucket.

## Deployments made before the bucket

Deployments made from this template before December 2026 have a **Storage** service (Silo) instead of the bucket, with `USE_MINIO=1` on Plane API. They keep working unchanged after an update: the scripts detect that setup and keep using it.

## Licence

Plane is © Plane Software, Inc., released under the GNU Affero General Public License v3.0. The files in this repository are released under the same licence (see `LICENSE`).
