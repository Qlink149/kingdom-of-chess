# Kingdom of Chess

Calling dashboard for [Kingdom of Chess](https://kingdomofchess.com/). The backend is FastAPI and the frontend is React. Outbound calls, recordings, and transcripts come from [Vaanii](https://www.vaanii.ai/docs).

## Setup

1. Copy `backend/env.example` to `backend/.env` and set `MONGO_URL`, `VAANII_API_KEY`, and `VAANII_CAMPAIGN_ID`.
2. Copy `env.example` values into the frontend environment (`REACT_APP_BACKEND_URL`).
3. Start the API from `backend/` and the React app from `frontend/`.

## Vaanii

Create an API key at [app.vaanii.ai](https://app.vaanii.ai/dashboard/api-keys). The key is sent as `X-API-Key`.

After the API is live, set the campaign webhook to:

`https://<your-api-host>/api/webhooks/vaanii`

Or set `VAANII_WEBHOOK_URL` to that address so startup registers it.

The AI Calling page fetches recordings and transcripts with `POST /api/call-history/sync` (`GET /api/v1/calls/history` and `GET /api/v1/calls/{call_id}`). Opening a call that is still missing audio also refreshes that one recording.

Keep the API process always-on. A sleeping free host will drop background CSV jobs and inbound webhooks.
