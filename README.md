# Voice debugger

A conversation and audio inspector for Hermes machines.

## Compatibility

Requires a Hermes installation with hermes-converse server recording enabled and the
active-conversation format specified in
[hermes-converse/specs/recordings.md](https://github.com/Keryxion/hermes-converse/blob/main/specs/recordings.md).
Requires the writer changes in [hermes-converse PR #247](https://github.com/Keryxion/hermes-converse/pull/247).
Idle connections create no recordings; follow-ups and barge-in stay together until standby
and playback completion. Failed activations remain inspectable. Each recording shows its
completion reason or Active. Update writer and reader together and delete old recordings.

Requires the Hermes gateway Webapp (hermes-agent 1.0 or later) behind its sign-in gate, with
`GET /api/auth/me` returning the signed-in session. Serve the viewer and the Webapp on the same
origin so the Webapp's session cookies reach both. Configure `WEBAPP_URL` and `WEBAPP_PATH` for
the installation. The viewer denies recording access when the Webapp is unavailable or
answers anything but a session.

Selecting a recording updates the address bar to `/ui/voice-debugger/recordings/input-<id>`. Copy that URL to
open the same recording directly, including after signing in. Browser Back and Forward follow
recording selections. Shared links require the existing Webapp sign-in.

Select a recording to see conversation bubbles with microphone and reply playback, spectrograms,
10 ms RMS/peak graphs, and clipping percentages. Click a graph to seek. Expand **Microphone during
this reply** to compare echo against reply audio. The microphone window also covers captured context and failed attempts
with no transcripts. Expand the JSONL timeline for the original events.

Each recording shows its outcome in the sidebar and above the diagnostics: what started it,
how it ended, how many captures started, each endpoint's reason and speech duration, and the
transcript. A recording that started from a wake (or a client `heard`) and ended with no capture,
for example `wake_timeout`, is flagged **Missed request**: the device was listening, but the server
never captured the request. Denied wakes, mute and stopped or incomplete recordings are not flagged.

The **VAD timeline** plots each Silero block's RMS against the energy threshold (log scale) and its
speech probability, at the block's processing time, with wake, `heard`, client state, capture,
endpoint and end markers. Reply playback is shaded grey. **Loud but not voiced** stretches are shaded
red: blocks outside playback at 1.5× the energy threshold or more, while the probability stays below
the speech threshold, joined across gaps of up to 500 ms and lasting at least the minimum speech
duration. In a missed request this is the sign of a detector that did not hear speech that was there;
music produces it too, so it does not flag a recording by itself. Click the timeline to inspect the
microphone at that time.

Wake arbitration lists candidate confidence, volume and detection time, with the winner and
ranking input that decided the election. Volume-led elections also show raw dBFS, the configured
per-device correction, adjusted dBFS, confidence bonus and final composite score. Capture diagnostics show VAD acceptance/rejection,
endpointing and STT start/skip/error/completion even when there are no conversation frames.
Activations without turns still have microphone playback and graphs. Recorder overflow is
shown as an incomplete capture, rather than implying the server rejected speech.

The sidebar groups recordings by **day → device**, using the browser's local timezone.
Days are newest first; devices are alphabetical; recordings within each device are ordered
by most recent recorded event/audio, newest first. A recording appears once, under its last
activity day, even if it started on an earlier day. Continuous idle audio also counts as activity.
Day and device groups can be collapsed; refreshes preserve their open/closed state while they
remain in the list. Filtering searches device names and session/recording IDs across all groups.
The trash button on a day moves every recording in that day to `deleted/`; a device's trash
button moves every recording for that device within that day. Both act immediately without
confirmation, including recordings hidden by the search filter. Hover or focus the trash
button for the full group count. New recordings arriving after the click are left alone.

The sidebar updates every two seconds while the page is visible. Select a recording and use
**Delete recording** to move its microphone WAV, reply WAV and JSONL into a private
`deleted/` folder inside the recording directory, removing the set from the viewer immediately
without a confirmation dialog. Deletion requires the same Webapp sign-in as viewing. An active recorder opens a fresh set on its next event.

## Authentication

Uses the Hermes gateway Webapp's sign-in. Already signed into the Webapp? The same session
cookies work here. Otherwise follow **Sign in** in the viewer. The viewer has no password form
and stores no passwords or accounts.

Every `/api/` request forwards the browser's `Cookie` header, and nothing else, to
`GET {WEBAPP_URL}/api/auth/me` over loopback. Only HTTP 200 with a JSON session allows the
request. A 401 is answered with 401; any other status, a body that is not a session, a timeout
or a connection error is answered with 503. Recording files and text require authentication;
no recordings go in Git.

The browser must send the Webapp's cookies to the viewer's path. The Webapp scopes its cookies
to the `X-Forwarded-Prefix` it is served under: behind a proxy that strips `/ui` they are named
`__Secure-hermes_session_…` with `Path=/ui`, and the browser does not send those to
`/voice-debugger/`. A viewer outside the Webapp's cookie path never sees a session and answers
401 to a signed-in browser. Two layouts work: the viewer inside the Webapp's mount, which is
what `deploy/` sets up (the Webapp at `/ui/`, the viewer at `/ui/voice-debugger/`), or the Webapp
at the root of the origin (no prefix, `Path=/`, `WEBAPP_PATH=/`) with the viewer at any path.

The Webapp's sign-in page returns only to a path inside its own mount (`next` is a same-origin
path taken relative to it). When the viewer is served inside `WEBAPP_PATH`, **Sign in** opens
`{WEBAPP_PATH}/login?next=…` and returns to the recording that was open. Otherwise it opens
`{WEBAPP_PATH}/` in a new tab; sign in there, return and choose **I'm signed in**.

The Webapp renews an expired access token from the refresh cookie while answering the check,
so the viewer keeps working for as long as the Webapp sign-in lasts. The renewed cookies are
not passed back to the browser; it gets its own the next time it loads the Webapp. That is
safe with the password provider, whose refresh tokens stay valid after use. A provider that
rotates refresh tokens and detects reuse can end the sign-in when the viewer's check spends
one, so open the Webapp before the viewer once the access token has expired.

Each renewal writes a `refresh_success` record to the Webapp's audit log, and a browser still
holding the old cookies would cause one on every request. So an answer that renewed the session
is reused for 60 seconds for requests carrying exactly the same `Cookie` header: about one
renewal a minute while the viewer is open, until the browser loads the Webapp. During those 60
seconds a sign-out in the Webapp is not yet seen by the viewer. A session the Webapp accepts
without renewing is checked on every request, and a 401 or 503 is never reused.

`WEBUI_URL` and `WEBUI_PATH` (the earlier hermes-webui integration) are no longer read.

## Run

Python 3.11+:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
RECORDINGS_DIR="$HOME/.hermes/logs/converse-recordings" .venv/bin/python server.py
```

Recordings default to `$HERMES_HOME/logs/converse-recordings`, with `HERMES_HOME` defaulting to
`~/.hermes`. `RECORDINGS_DIR` overrides the recording directory.

Listens only on `127.0.0.1:8793`. `WEBAPP_URL` defaults to `http://127.0.0.1:9119`, `WEBAPP_PATH` to
`/ui` and `PORT` to 8793.
Traefik strips the viewer's URL prefix before forwarding. Frontend assets are local, without a CDN or build.
Enable capture in hermes-converse separately with `HERMES_VOICE_DEBUG=1` and
`HERMES_CONVERSE_SERVER_RECORDING=1` in the gateway service environment, then restart that service.

## Deployment

For PR deployments to selected alpha hosts, see [deploy/README.md](deploy/README.md).

Deploy a Git checkout of `Keryxion/voice-debugger` to `~/voice-debugger`. Keep `origin`
pointing to that repository and the checkout clean so the deployed revision is discoverable:

```sh
git clone https://github.com/Keryxion/voice-debugger.git ~/voice-debugger
cd ~/voice-debugger
git remote -v
git rev-parse HEAD
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
install -m 644 deploy/voice-debugger.service ~/.config/systemd/user/voice-debugger.service
systemctl --user daemon-reload
systemctl --user enable --now voice-debugger
```

The service uses the current user's Hermes home. For a custom home or recording location, set
`HERMES_HOME` or `RECORDINGS_DIR` in a systemd service override, and add that recording
directory's parent to `ReadWritePaths` so deletion is permitted even if the recording
directory is removed and recreated. The unit sets `WEBAPP_URL=http://127.0.0.1:9119` and
`WEBAPP_PATH=/ui`. Change `WEBAPP_URL` when the gateway's Webapp (`webapp.host` and `webapp.port`
in the Hermes config) listens on another loopback address. Change `WEBAPP_PATH` when its
same-origin browser mount differs from `/ui` (use `/` for a root mount).

For Traefik, copy `deploy/traefik.yml`, replace `hermes.example.com` with the machine's hostname,
and adjust the entry point and certificate resolver to match its existing configuration.
Install that edited file into Traefik's dynamic configuration directory. It routes
`https://<hostname>/ui/voice-debugger/` to the local service, strips the URL prefix, and redirects
the earlier `/voice-debugger/` address there. The viewer has to sit inside the Webapp's mount
(see [Authentication](#authentication)): the file assumes the Webapp is routed at `/ui` with a
priority below 210. For another mount, change `/ui` in the rule, both middlewares and
`WEBAPP_PATH` together.

To update, fetch and check out the intended commit or branch, then run
`systemctl --user restart voice-debugger`. Use `git status`, `git remote -v`, and
`git rev-parse HEAD` to identify the deployed source; do not deploy loose source copies.
To remove, delete the viewer's Traefik configuration and disable the user service.

## Interpretation

- Expects the active-conversation hermes-converse format: `input-<id>.wav`, `input-<id>-output.wav`,
  and `input-<id>.jsonl`. Each WAV exists only if that direction captured audio.
  IDs are 32 hexadecimal characters. Live/incomplete final JSONL lines
  are tolerated, as are WAV headers that have not been finalized yet.
- Turns are grouped by `turn_id`; transcripts come from recorder-local diagnostic events,
  independently of the client's transcript option. Explicit capture and turn IDs join
  overlapping captures, interruptions, and replies. User transcripts carry the turn's
  wake-versus-follow-up origin and claim ID.
- The user card is microphone **context** before the reply, rather than a claimed precise VAD
  boundary. It can include silence and earlier playback. Long idle periods are limited to the
  last 120 seconds. Use the microphone window to inspect another section of the recording.
- Clips are limited to 120 seconds per request. Times above the graphs refer to wall-clock
  recording time; the playback axis follows the concatenated PCM samples. Missing packets and
  wall-clock gaps are visible in JSONL, and are not filled with synthetic silence.
- Reply clips select whole PCM chunks by turn ID and send-time window, preserving their
  beginning even when the server sends multiple chunks ahead of playback or adjacent replies
  share a timestamp. Microphone comparison continues through the explicit playback-end event,
  including completion by the server's playback timeout. These are playback context windows,
  not measured AEC delay.
- Reply timestamps are server chunk times, not measured speaker playback. The microphone is
  the signal received from the client, after any device processing; it is not pre-AEC capture.
- Spectrogram: Hann-windowed 512-point FFT, linear frequency axis, −100 to 0 dBFS color scale
  (dark to bright), at most about 700 time columns. RMS/peak are calculated every 10 ms from PCM.
  Clipping counts absolute sample values at or above 0.999 full scale.
- Files remain subject to the recorder's retention rules. The sidebar updates automatically;
  reselect a recording to update a conversation still being captured.
- The listing keeps each recording's sidebar summary in memory, keyed by the JSONL's inode,
  size and modification time, so a poll parses only new or changed recordings; entries for
  files that were deleted, moved to `deleted/` or expired are dropped. A restart starts empty.

## Verification

```sh
python -m unittest discover -s tests -v
node --check static/app.js
node --test tests/test_sidebar.cjs
```

For a **local synthetic-only** browser preview: `python tests/demo.py`, then open
`http://127.0.0.1:18793`. This runs a test Webapp session stub and generated tones in a temporary
directory; it is not a production authentication mode and must not be deployed as the service.
