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

Requires Hermes WebUI authentication with `/api/auth/status` returning `auth_enabled`
and `logged_in`, plus `/api/auth/login` for the viewer's sign-in form. Serve the viewer
and WebUI on the same origin so the WebUI session cookie reaches both. Configure
`WEBUI_URL` and `WEBUI_PATH` for the installation. Authentication must be enabled;
the viewer denies recording access when it is disabled or unavailable.

Selecting a recording updates the address bar to `/voice-debugger/recordings/input-<id>`. Copy that URL to
open the same recording directly, including after signing in. Browser Back and Forward follow
recording selections. Shared links require the existing WebUI login.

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
without a confirmation dialog. Deletion requires the same WebUI login as viewing. An active recorder opens a fresh set on its next event.

## False-wake reports and review requests

The sidebar's **Negative training samples** view lists automatically preserved wake captures,
with microphone/reply playback, reason, time and downloads for WAVs and report metadata.
“That was a false wake” saves the targeted capture immediately in
`negative-samples/<capture_id>/`, alongside the marker in the server's bounded turn log.
The report turn's microphone and reply are excluded; a self-reporting wake cannot become a
negative sample. Saved captures survive normal source retention until explicitly deleted.
There is no separate negative export step. **Delete negative sample** removes that saved folder.

**To review** browses review markers. “Please review this” asks “What should I look at?” unless
a reason was given inline; an unanswered question records an empty reason. Review requests do
not request standby or move files. **Export audio** later selects about the preceding five
minutes from the same conversation, including the request turn when present. Reply clips start
at the review cutoff and include all reconnect source sets. A ZIP contains per-turn WAVs and
`manifest.json`, published atomically in `to-review/<request_turn_id>.zip`. Source recordings
expire by age/count; the turn log has size-only retention and no age expiry. Export before
sources disappear. Exported ZIPs remain browsable after log rotation until **Delete export**.
Exports build one at a time on a dedicated worker, writing the ZIP directly to a private
temporary file before atomic publication. Queued exports wait asynchronously; reads and
unrelated deletions retain their own worker capacity. Deletion supersedes queued rebuilds
for that ZIP. If selected source audio disappears during a rebuild, the previous ZIP is kept;
a genuinely empty audio selection remains valid.

Both views support search and bookmarks (`?view=negative-samples`, `?view=to-review`) and use
the existing WebUI authentication. Requires the revised writer in
[hermes-converse PR #284](https://github.com/Keryxion/hermes-converse/pull/284).
Deleted working recordings are never imported or used as negative training samples.

## Authentication

Uses the existing Hermes WebUI login. Already signed into `/ui/`? The same session cookie works
here. Otherwise enter the WebUI password in the viewer or sign in at `/ui/login` and return.
Each data request validates the cookie with the loopback WebUI `/api/auth/status` endpoint.
The viewer stores no passwords or accounts. If WebUI authentication is unavailable or disabled,
access is denied. Recording files and text require authentication; no recordings go in Git.

## Run

Python 3.11+:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
RECORDINGS_DIR="$HOME/.hermes/logs/converse-recordings" .venv/bin/python server.py
```

Recordings default to `$HERMES_HOME/logs/converse-recordings`, with `HERMES_HOME` defaulting to
`~/.hermes`. `RECORDINGS_DIR` overrides the recording directory.

Listens only on `127.0.0.1:8793`. `WEBUI_URL` defaults to `http://127.0.0.1:8787` and `PORT` to 8793.
Traefik strips `/voice-debugger` before forwarding. Frontend assets are local, without a CDN or build.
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
directory is removed and recreated. Set `WEBUI_URL` when the local
WebUI listens on another address. Set `WEBUI_PATH` when its same-origin browser mount differs
from `/ui` (use `/` for a root mount).

For Traefik, copy `deploy/traefik.yml`, replace `hermes.example.com` with the machine's hostname,
and adjust the entry point and certificate resolver to match its existing configuration.
Install that edited file into Traefik's dynamic configuration directory. It routes
`https://<hostname>/voice-debugger/` to the local service and strips the URL prefix.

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
`http://127.0.0.1:18793`. This runs a test WebUI status stub and generated tones in a temporary
directory; it is not a production authentication mode and must not be deployed as the service.
