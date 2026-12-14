# MeetMind

Teams lose decisions and tasks after meetings. MeetMind turns a meeting recording into:

1. A transcript with speaker labels and timestamps
2. A short summary with key decisions
3. Action items with an owner, deadline and priority
4. An email, and optionally a Slack message, with the results

All AI work uses the Google Gemini API. No local models are needed.

## Architecture

```mermaid
flowchart LR
    Browser --> Web[React app on nginx]
    Web -->|/api| API[FastAPI]
    Client[API client] --> API
    API --> DB[(PostgreSQL)]
    API -->|rate limit, enqueue| Redis[(Redis)]
    Redis --> Worker[Celery worker]
    Worker --> Graph
    subgraph Graph[LangGraph pipeline]
        T[transcribe] --> S[summarize] --> E[extract_actions] --> N[notify]
    end
    T & S & E <--> Gemini[Gemini API]
    Graph <-->|result cache| Redis
    Graph --> DB
    N --> Mail[Email / Slack]
```

The API only stores the upload and queues a job. The worker does everything that calls Gemini.
If a node fails, the graph stops and the meeting is marked `failed`, ready to be retried.

## Setup

You need Docker with Docker Compose.

1. Create your settings file:

   ```bash
   cp .env.example .env
   ```

2. In `.env`, set `GEMINI_API_KEY` and replace `JWT_SECRET` with a long random value:

   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

3. Start everything. Database migrations run automatically.

   ```bash
   docker compose up --build
   ```

4. Open the app at <http://localhost:3000>. The API documentation is at
   <http://localhost:8000/docs>.

### Get a Gemini API key

1. Sign in to [Google AI Studio](https://aistudio.google.com/apikey).
2. Select **Create API key** and choose or create a project.
3. Copy the key into `GEMINI_API_KEY`.

### Send email with Gmail

Gmail needs an app password, not your normal password.

1. Turn on [2-Step Verification](https://myaccount.google.com/security) for your Google account.
2. Create a password at [App passwords](https://myaccount.google.com/apppasswords).
3. Set `SMTP_USER` and `SMTP_FROM` to your Gmail address, and `SMTP_PASSWORD` to the app
   password without spaces.

For Slack, create an [incoming webhook](https://api.slack.com/messaging/webhooks) and set
`SLACK_WEBHOOK_URL`. A channel that is not configured is skipped with a warning in the log.

After changing `.env`, run `docker compose up -d` again to apply it.

## Configuration

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini access and the model used for every call |
| `DATABASE_URL`, `REDIS_URL` | Connections; the defaults match `docker-compose.yml` |
| `JWT_SECRET`, `JWT_EXPIRE_MINUTES` | Access token signing and lifetime |
| `SMTP_*`, `SLACK_WEBHOOK_URL` | Notifications (optional) |
| `MAX_UPLOAD_MB` | Largest accepted file |
| `RATE_LIMIT_PER_MINUTE` | Uploads per user per minute |
| `UPLOAD_DIR` | Optional. Where audio is stored, default `uploads` |
| `MAX_AUDIO_MINUTES` | Optional. Longest accepted recording, default 90 |
| `CORS_ORIGINS` | Optional. Comma-separated origins for a separately hosted frontend |

## API

Everything except `/health`, `/auth/register` and `/auth/login` needs an
`Authorization: Bearer <token>` header.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Status of the API, database and Redis (503 if one is down) |
| POST | `/auth/register` | Create an account |
| POST | `/auth/login` | Get an access token |
| POST | `/meetings` | Upload `file` and `title`, optionally `notify_emails`; returns 202 |
| GET | `/meetings` | List meetings: `?page=&size=&status=` |
| GET | `/meetings/{id}` | Full results |
| GET | `/meetings/{id}/status` | Status only, for polling |
| POST | `/meetings/{id}/retry` | Process a failed meeting again |
| DELETE | `/meetings/{id}` | Delete a meeting, its action items and its audio |
| GET | `/action-items` | List action items: `?status=&owner=&priority=` |
| PATCH | `/action-items/{id}` | Change `status`, `owner`, `deadline` or `priority` |

Errors always look like this:

```json
{"error": {"code": "rate_limited", "message": "Limit of 10 uploads per minute reached"}}
```

### Examples

```bash
API=http://localhost:8000

curl -X POST $API/auth/register -H "Content-Type: application/json" \
  -d '{"email": "me@example.com", "password": "a-long-password"}'

TOKEN=$(curl -s -X POST $API/auth/login -H "Content-Type: application/json" \
  -d '{"email": "me@example.com", "password": "a-long-password"}' \
  | python -c "import json, sys; print(json.load(sys.stdin)['access_token'])")

curl -X POST $API/meetings -H "Authorization: Bearer $TOKEN" \
  -F "file=@meeting.mp3" -F "title=Weekly sync" -F "notify_emails=a@example.com,b@example.com"

curl $API/meetings/MEETING_ID/status -H "Authorization: Bearer $TOKEN"
curl $API/meetings/MEETING_ID -H "Authorization: Bearer $TOKEN"
curl "$API/action-items?status=open&priority=high" -H "Authorization: Bearer $TOKEN"

curl -X PATCH $API/action-items/ITEM_ID -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"status": "done"}'
```

## Frontend

The React and TypeScript app is in `frontend/`. It is built with Vite and runs as its own `web`
service, where nginx serves the files and forwards `/api` to the API.

For development with live reload, keep the Docker stack running and start Vite, which forwards
`/api` in the same way:

```bash
cd frontend
npm ci
npm run dev      # http://localhost:5173
```

## Tests

### Backend

The tests need no API key, SMTP server, database or Redis. They require Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
ruff check .
```

### End to end

This drives the real app in Chrome: it registers, uploads a recording, waits for Gemini, checks the
results, ticks off an action item and deletes the meeting. It needs the Docker stack running, a
valid `GEMINI_API_KEY` and Chrome, and uses a small amount of Gemini quota. Each run leaves an
`e2e-...@example.com` account behind.

```bash
cd frontend
npm ci
npm run test:e2e
```

### Dependencies

To change a Python dependency, edit `requirements.in` or `requirements-dev.in` and regenerate the
pinned files with [uv](https://docs.astral.sh/uv/):

```bash
uv pip compile requirements.in --universal --python-version 3.11 -o requirements.txt
uv pip compile requirements-dev.in --universal --python-version 3.11 -o requirements-dev.txt
```

## Design decisions

**Processing**

- **Expected and unexpected errors differ.** When Gemini fails after its retries, the meeting is
  marked `failed` straight away. Unexpected errors, such as a lost database connection, are
  retried twice by Celery first.
- **Time limits.** The pipeline stops itself after 14 minutes so it can record the failure before
  Celery's 15-minute hard limit kills the process.
- **One set of connections per task.** Each task runs in its own event loop, and database
  connections cannot be shared between loops.
- **Silent recordings fail** with "No speech was detected", because a summary of an empty
  transcript would be invented.
- **Relative dates** are resolved against the upload date in UTC, as the recording date is unknown.
- **Malformed deadlines** from Gemini are dropped instead of failing the whole meeting.

**Cost control**

- **Duplicate audio** copies the results of your own earlier meeting. Copied action items start as
  open, and the new meeting's recipients are still notified.
- **The Redis cache key includes the prompt**, so editing a prompt does not return old results. It
  is shared between users, but a hit requires having the identical audio file.
- **If Redis fails during processing**, caching is skipped and Gemini is called directly.

**Uploads**

- **Files are checked by content.** A file whose duration cannot be read is rejected.
- **WebM duration** is read by a small parser in `app/services/webm.py`. `mutagen` does not support
  WebM, and browser recordings often omit the duration. This avoids adding ffmpeg to the image.
- **Rate limiting** counts accepted requests over a sliding 60 seconds, including uploads that then
  fail validation.

**Frontend**

- **The app and API share one origin** through the `/api` proxy, so no CORS setup is needed. Set
  `CORS_ORIGINS` only if you host the frontend on another domain.
- **The access token is kept in `sessionStorage`**, so closing the tab logs you out.

**Security**

- Other users' resources return 404, so their existence is not revealed.
- Credentials are never sent to an SMTP server over an unencrypted connection.
- PostgreSQL and Redis are not published outside the Docker network. Their default credentials are
  for local use; change them, and add HTTPS, before deploying.

**Known limits**

- Audio is stored on a volume shared by the API and worker. Running them on separate machines would
  need object storage such as S3.
- If an error occurs after the notification is sent but before the meeting is saved as completed, a
  retry can send the notification twice.
- `notify_emails` accepts up to 20 addresses, and any registered user can send to them. Add email
  verification before opening registration to the public.

## Metrics to record

| Metric | How to measure it | Result |
|---|---|---|
| Processing time per meeting | `seconds=` on `status=completed` log lines | |
| Tokens per meeting | Sum `total=` on `gemini_usage` lines for one `meeting=` id | |
| Cache hit rate | `result=hit` ÷ all `gemini_cache` lines | |
| Action-item accuracy | Compare with a hand-written list for 5 sample meetings | |

```bash
docker compose logs worker | grep -E "gemini_usage|gemini_cache|status=completed"
```

For accuracy, record for each sample how many real action items were found, how many were missed and
how many were invented, then check the owners and deadlines of those that were found.
