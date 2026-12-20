# Outside services: what to set up and how to prove it works

Everything goes in `backend/.env` (copy `backend/.env.example`). Restart the site after changing it.
None of these keys may be committed: `.env` is git-ignored.

| Service | Needed for | Required? | Setting(s) |
|---|---|---|---|
| TMDB | real catalogue, posters, cast, 6-hourly sync, new releases while typing (FR-05) | **yes** (else only the 11 demo films) | `TMDB_API_KEY` |
| Wikipedia | plot text the Spoiler Shield compares against | no key; runs with the TMDB sync | - |
| Google OAuth 2.0 | "Continue with Google" (FR-01) | optional | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` |
| SMTP (Gmail) | password-reset and poll e-mails (FR-15) | optional (else Admin > Mailbox) | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` |
| AI second opinion | - | **leave off** (no AI in the engines) | `AI_REVIEW_ENABLED=0` |

## 1. TMDB (E3 owner: Ashutosh)

1. Sign up at themoviedb.org, then Settings > API > request a key (type "Developer", any app URL).
2. Copy the **API Key (v3 auth)**, not the long "Read Access Token".
3. `.env`: `TMDB_API_KEY=xxxxxxxx`
4. Check it: `check_tmdb.bat` (or `python -m scripts.check_tmdb`) prints the status of one request.
5. Start the site, sign in as admin, **Admin > System > Sync catalogue**. Within a minute the System tab shows films
   synced and plot fetches queued. The automatic sync then runs 2 minutes after every start and every 6 hours.
6. Evidence for FR-05: a screenshot of Admin > System after the sync, and `GET /api/health` showing `films_indexed`
   in the hundreds.

## 2. Google sign-in (E4 owner: Omkar)

1. console.cloud.google.com > create a project "CineLog".
2. APIs & Services > OAuth consent screen > External > app name CineLog, your e-mail; add your team's addresses as
   test users.
3. Credentials > Create credentials > OAuth client ID > **Web application**. Under *Authorised redirect URIs* add
   exactly the one you use:
   * `start_site.bat` (one port): `http://localhost:8000/api/auth/google/callback`
   * `start_https.bat`: `https://localhost:8443/api/auth/google/callback`
   * development mode (`start_dev.bat`): `http://localhost:8000/auth/google/callback`
4. `.env`: `GOOGLE_CLIENT_ID=...apps.googleusercontent.com`, `GOOGLE_CLIENT_SECRET=...`, and
   `GOOGLE_REDIRECT_URI=` the same URI as in step 3.
5. Sign in page > **Continue with Google**. A new Google account becomes a Viewer; an existing e-mail is linked.
6. Evidence for FR-01: screen recording of the Google sign-in and the `user.register ... google` row in Admin > Audit log.

## 3. E-mail through Gmail (E3 owner: Ashutosh)

1. The sending Google account needs 2-Step Verification on.
2. myaccount.google.com > Security > **App passwords** > create one called CineLog (16 letters).
3. `.env`:
   ```
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USER=your.address@gmail.com
   SMTP_PASSWORD=the16letterapppassword
   SMTP_FROM=your.address@gmail.com
   ```
4. Sign out, use "Forgot your password?" with a real address. The outbox row in Admin > Mailbox turns `sent`
   (instead of `logged`) and the e-mail arrives.
5. Evidence for FR-15 ("delivered within 5 minutes"): the e-mail's received time next to the outbox row's time.

## Wikipedia plot retrieval

The backend uses a descriptive User-Agent with the public project URL by default.
Optionally set `WIKIPEDIA_CONTACT` to a real project contact address or website.
Wikipedia does not need an API key. Requests are serialized and spaced apart;
HTTP 403 stops further requests until the process is restarted after resolving
the restriction, and temporary server/rate-limit errors do not mark a plot as absent.
Do not bypass Wikimedia restrictions.

After correcting a past lookup failure, reset only missing plots' checked flag
on a backed-up database while the site is stopped, then sync gradually.

