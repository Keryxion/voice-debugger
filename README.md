# Voice debugger

A conversation and audio inspector for Hermes machines.

## Compatibility

Requires a Hermes installation with hermes-converse server recording enabled and the
three-file recording format documented below. Basic Hermes chat/session logs alone are
not sufficient; diagnostic detail depends on the events emitted by the recorder version.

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
this reply** to compare echo against reply audio. The microphone window also covers idle audio or
connections with no transcripts. Expand the JSONL timeline for the original events.

Wake arbitration lists candidate confidence, volume and detection time, with the winner and
ranking input that decided the election. Volume-led elections also show raw dBFS, the configured
per-device correction, adjusted dBFS, confidence bonus and final composite score. Capture diagnostics show VAD acceptance/rejection,
endpointing and STT start/skip/error/completion even when there are no conversation frames.
Activations without turns still have microphone playback and graphs. Recorder overflow is
shown as an incomplete capture, rather than implying the server rejected speech.

For older captures, the viewer can compare candidates with matching recorded wake-decision
timestamps and show this session's onset, endpoint and turn-result messages from the local
`$HERMES_HOME/logs/gateway.log`. These are labeled as reconstructed comparisons or server-log
observations; the original JSONL is not modified.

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

Clone the repository to `~/voice-debugger` on the Hermes machine and create its Python environment:

```sh
cd ~/voice-debugger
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

To update, copy or pull the latest checkout and run `systemctl --user restart voice-debugger`.
To remove, delete the viewer's Traefik configuration and disable the user service.

## Interpretation

- Expects the three-file hermes-converse format: `input-<id>.wav`, `input-<id>-output.wav`,
  and `input-<id>.jsonl`. IDs are 32 hexadecimal characters. Live/incomplete final JSONL lines
  are tolerated, as are WAV headers that have not been finalized yet.
- Turns are grouped by `turn_id`; transcripts come from recorder-local diagnostic events,
  independently of the client's transcript option. Older captures without these events can
  display server transcript frames when present.
  Wake-word grants are shown on the user card, with the wake phrase and claim ID; new diagnostic
  transcripts carry the turn's wake-versus-follow-up origin explicitly.
- The user card is microphone **context** before the reply, rather than a claimed precise VAD
  boundary. It can include silence and earlier playback. Long idle periods are limited to the
  last 120 seconds. Use the microphone window to inspect another section of the recording.
- Clips are limited to 120 seconds per request. Times above the graphs refer to wall-clock
  recording time; the playback axis follows the concatenated PCM samples. Missing packets and
  wall-clock gaps are visible in JSONL, and are not filled with synthetic silence.
- Outgoing clips select whole PCM chunks by send time, preserving their beginning even when
  the server sends multiple chunks ahead of playback. Microphone comparison continues through
  the client's listening report for the turn; without one, it estimates completion from queued
  PCM duration. These are playback context windows, not measured AEC delay.
- Reply timestamps are server chunk times, not measured speaker playback. The microphone is
  the signal received from the client, after any device processing; it is not pre-AEC capture.
- Spectrogram: Hann-windowed 512-point FFT, linear frequency axis, −100 to 0 dBFS color scale
  (dark to bright), at most about 700 time columns. RMS/peak are calculated every 10 ms from PCM.
  Clipping counts absolute sample values at or above 0.999 full scale.
- Files remain subject to the recorder's retention rules. The sidebar updates automatically;
  reselect a recording to update a connection still being captured.

## Verification

```sh
python -m unittest discover -s tests -v
node --check static/app.js
node --test tests/test_sidebar.cjs
```

For a **local synthetic-only** browser preview: `python tests/demo.py`, then open
`http://127.0.0.1:18793`. This runs a test WebUI status stub and generated tones in a temporary
directory; it is not a production authentication mode and must not be deployed as the service.
