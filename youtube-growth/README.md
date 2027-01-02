# Medyantep TV YouTube Growth Panel

This is the first-stage, static dashboard for the Medyantep TV channel. It reads private channel analytics only after the channel owner explicitly grants Google OAuth consent.

## Setup
1. In Google Cloud Console, create/select a project.
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Configure the OAuth consent screen and add the channel owner's Google account as a test user while the app is in testing.
4. Create an OAuth 2.0 **Web application** client ID. Add the exact deployed dashboard origin to Authorized JavaScript origins (for example, `https://medyantep.com.tr`).
5. Open `/youtube-growth/`, paste the OAuth client ID, and select **YouTube Studio verilerini bağla**.
6. Do not publish a client secret or API key in this repository. This browser-only first stage uses OAuth access tokens in memory and requests read-only scopes.

## Current scope
- Authenticated channel subscriber count.
- Last 28 days of views, subscribers gained and estimated watch time.
- Daily views chart.
- No automated subscriptions, views, likes, comments, or other artificial engagement.

## Next stages
- Add video-level performance and audience-retention analysis.
- Add a weekly content calendar and Shorts idea generator.
- Add title/description/thumbnail checklists and editorial workflow.
- Add server-side scheduled reports only after secure hosting and explicit configuration.

## Important
The dashboard must be opened on the exact authorized origin. Google OAuth may require publishing/verification depending on the consent-screen configuration and requested scopes. API access and quota are subject to Google's terms.
