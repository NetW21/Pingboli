# Cloud Run Deployment Guide — PingBoli

## Prerequisites
- Google Cloud CLI (`gcloud`) authenticated with a billing-enabled project
- Secret Manager or Cloud Run env vars for `GEMINI_API_KEY` and `GEMINI_LIVE_MODEL`

## Build & Deploy

```bash
export PROJECT_ID="your-gcp-project"
export REGION="asia-south1"

gcloud builds submit --tag "gcr.io/${PROJECT_ID}/pingboli" .

gcloud run deploy pingboli \
  --image "gcr.io/${PROJECT_ID}/pingboli" \
  --region "${REGION}" \
  --platform managed \
  --allow-unauthenticated \
  --session-affinity \
  --timeout 3600 \
  --set-env-vars "GEMINI_LIVE_MODEL=gemini-4-live,GEMINI_API_VERSION=v1beta,GEMINI_VOICE_NAME=Kore,PRICE_INPUT_TOKEN_PER_1M=0.35,PRICE_OUTPUT_TOKEN_PER_1M=1.40,PRICE_AUDIO_INPUT_PER_MIN=0.025,PRICE_AUDIO_OUTPUT_PER_MIN=0.090" \
  --set-secrets "GEMINI_API_KEY=GEMINI_API_KEY:latest"
```

## Important Cloud Run Notes for WebSockets & SQLite
1. **WebSocket Timeout & Session Affinity**: Use `--timeout 3600` and `--session-affinity` so long-lived `/ws/voice` bidirectional audio streams stay pinned to the container holding the active Gemini Live `session_resumption` handle.
2. **SQLite Persistence**: The container defaults `PINGBOLI_DB_PATH=/tmp/pingboli.db` for ephemeral demos; mount a Cloud Storage FUSE volume or switch to Cloud SQL for multi-instance persistent ticketing.
3. **Zero Hardcoded Secrets**: Never bake `.env` or `GEMINI_API_KEY` into the Docker image; inject via Secret Manager (`--set-secrets`).
