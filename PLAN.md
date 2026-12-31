# enCadence Voice System: plan

One place to manage a family's or small organization's voice assistants: who may use them, which
LLM, STT and TTS each device talks to, and which devices are trusted.

Status, 2026-12-29: Milestone 0 (s2s 0.7.1) is done: installed, and tested with the phone and the speaker talking at once.
Milestone 1: the s2s part (0.8.0) is merged and installed on the server with the models `skylar` and `home`; the phone and the speaker
were tested on different models at once. Tests 1 and 2 pass: nothing crossed,
and s2s adds about 0.15 s whether 1 or 16 callers talk (measured on the PC, not on the server). Tests 3 and 4 pass
with the real services on the server, results below. Each assistant now has its own Device Tools key, limited to chosen phones:
`skylar` reaches the Pixel 8 Pro, `home` has no key, and the shared key is off. **Milestone 1 is done.**
Milestone 2: the s2s part (0.9.0) is merged and installed on 192.168.1.10 since 2026-12-30. Voice tests passed and `models.yaml` is deleted. The Device Tools Server part is built and tested on its branch `management-api`, merged and installed on 192.168.1.11 with the switch off:
turning it on closes single sign-on on the admin page, so that waits for the console. speaker-id's part (0.7.0) is merged
and installed on 192.168.1.10, with its switch off for the same reason. The shared test in [tests](tests/README.md) passes for all three
parts, so Milestone 2 is done. Milestone 3 is built and tested on the
branches `realtime-certificates`: merged in speech2speech (PR #21) and installed on 192.168.1.10 on
2026-12-30, `skylar` set to `optional`, tested with the Pixel: green badge, its key alone
refused. The Android part is merged too (PR #9), not yet released.

Later, not urgent (Hermes profile `home`): turn off `code_execution`, and replace the private Home Assistant MCP address, which was
shown in a Claude session on 2026-12-29.

**Live load test, 2026-12-29.** Simulated callers, all asking at the same moment (the worst case). 82 of 82 turns answered, no
mix-ups, no pauses in the speech. Seconds from the end of the question to the first sound, typical / slowest:

| Callers | One OmniVoice | Two OmniVoice | MiniMax |
|---|---|---|---|
| 1 | 3.2 / 3.3 | | 2.5 / 2.5 |
| 2 | 3.8 / 4.9 | 3.1 / 4.6 | |
| 3 | 3.9 / 5.9 | 4.3 / 5.4 | 3.2 / 4.5 |
| 4 | 5.2 / 7.1 | 4.9 / 7.2 | |
| 6 | 6.7 / 10.2 | 6.3 / 10.5 | |

- One OmniVoice container is enough: the GPU makes about 8 s of speech per second with one or two.
- Whisper added the most delay under load, apparently taking one request at a time. The table was measured with `large-v3`.
  Since then it runs `large-v3-turbo`: 0.57 s instead of 1.06 s for one request, 2.0 s instead of 4.2 s typical with six at once,
  and still 18 of 18 test questions word for word.
- `skylar` and `home` at the same time: 12 of 12 turns, and each profile's history held only its own chats.

## Parts

On 2026-12-31 the repositories were renamed on GitHub: `encadence-speech2speech`, `encadence-device-tools`, `encadence-mobile-assistant`
(the Android app) and `encadence-smart-speaker` (agent-voice-assistant). Folders and installed programs keep their names, which this plan uses.

| Part | Repository | Job |
|---|---|---|
| speech2speech (s2s) | public | Runs conversations |
| speaker-id | inside speech2speech | Recognizes voices |
| Device Tools Server | private | Lets Hermes use tools on phones |
| Android assistant | private | Phone app |
| agent-voice-assistant | public | Room speakers on small ARM64 boards (SBCs) |
| **enCadence console** (new) | this one | Admin and user website, combined Compose file, tests across parts |

Each part keeps its own repository, releases and standalone mode. This folder holds only the console; the other
repositories sit beside it in `Code_base`.

## Words used here

- **Connection**: one LLM, STT or TTS service, with its address and key.
- **Model**: a named combination of three connections plus voice and settings. Devices send this name.
- **Key**: what a device signs in with. Each device gets its own.
- **Person**: someone who signs in to the console.

## What I found (code read or run on 2026-12-29)

s2s 0.7.0 is closer to the goal than expected. Each connection already has its own queues, conversation,
echo canceller and threads, and Hermes gets a separate chat per connection. What's missing is choosing
different backends per connection. Problems to fix, most important first:

| # | Finding | Evidence |
|---|---|---|
| 1 | **Devices that connect at nearly the same time get each other's cancel control.** Interrupting one can then cut off another's reply, and the first one's own reply keeps generating. No words cross. Likely when all speakers reconnect after a restart. | Ran the real builder: 2 sessions 0 to 100 ms apart were miswired in all 40 tries; 300 ms apart, in none of 10. `build_session_pipeline` writes each session's controls into shared settings, and connections are built in parallel. |
| 2 | **`/v1/sessions` needs no key and answers from `voice.example.com`.** `/v1/usage` has no key check either. They show when someone talks and how much, not what they say. | Requested `/v1/sessions` without a key: 200 |
| 3 | **What people say goes to the server log**, at the normal log level. | `remote_openai_stt_handler.py:156`, `transcription_notifier.py:96` |
| 4 | **Voice names are shared by everyone.** One speaker list serves all calls, so one person's agent could be told another person's name. | `HandlerFactory.speaker_client` |
| 5 | **Hermes mode, LLM warm-up and the limits on simultaneous requests apply to the whole server.** A slow service used by one model would hold up the others, and a waiting turn waits forever. | `_backend_is_hermes`, `_warmed`, `utils/concurrency.py` |
| 6 | **The June load test lost 30% of turns at 4 at once and 50% at 8**; 2 at once was fine. Hermes and MiniMax were blamed, but that was never measured separately. Expected peak use is 2 to 3. | `docs/LATENCY.md` §7.2 |
| 7 | **A room speaker that keeps a connection ready uses a session slot all day.** Four speakers and a few phones need about 12 slots even if nobody is talking. | `warm_connection` in agent-voice-assistant |
| 8 | **A new SBC install gets untested libraries.** `openai>=1.60` has no upper limit, and 3.76 is current. | `pyproject.toml` |
| 9 | **After speech-to-text failed or heard no words, a session stayed deaf** until it reconnected. Fixed in 0.8.0. | `tests/test_model_isolation.py` fails on the old code |
| 10 | **OmniVoice makes one clip at a time** and refuses requests when 8 are waiting, so callers on it queue behind each other. | its `server.py`, `OMNIVOICE_MAX_QUEUE=8` |

The existing s2s tests: 498 pass, 1 fails on Windows only (it checks Linux file permissions).

### Live setup (read on 2026-12-29)

| Host | Runs |
|---|---|
| 192.168.1.10 (RTX 3060 12 GB) | s2s and speaker-id (compose stack in `~/speech2speech`, code same as `main`), OmniVoice on port 8008 |
| 192.168.1.11 | Device Tools Server, Hermes |

- The live voice comes from **MiniMax**, not OmniVoice. The s2s setting for the self-hosted TTS still points at port 9090, where nothing runs.
- **s2s can't use OmniVoice yet.** s2s calls `/v1/audio/speech/stream`; OmniVoice offers only the standard `/v1/audio/speech`.
- Hermes profiles are chosen by address (`:8642/p/<profile>/v1`), so `home` can be a second model without another Hermes server.

## Decisions

### Management APIs, not a shared database
Each part gets a small management API on its own internal port. A shared database would tie every part to the
same table layout, so they could no longer be updated or run separately, and SQLite is a poor fit for sharing
between containers.

`UNIFIED_SYSTEM_ACCESS`:
- **False** (default): as today. Settings come from `.env` and local files; the part's own pages work.
  Turning it off again closes only the API. A part that has a database keeps using it, so revoked keys stay revoked.
- **True**: the management API starts. It needs a key of at least 32 characters, or the part refuses to start.
  The part's own admin page only keeps its emergency local login.

### Every part keeps what it needs to run
If the console is down, calls, tools and voice recognition keep working.

| Data | Kept by |
|---|---|
| People, roles, who may use what | Console |
| Connections, models, device keys (hashed) | s2s |
| Phones, tool permissions, phone certificates | Device Tools Server |
| Voiceprints and consent | speaker-id |

Blocking someone must reach every part. The console keeps trying and shows any part that hasn't confirmed.

### Three roles from the start
Yes: adding the third role now is cheap, and adding it later means reworking every permission check.

| | Admin | Builder | User |
|---|---|---|---|
| Approve people, set roles | yes | | |
| Add connections to any address | yes | | |
| Add their own services (agent, STT, TTS) at public internet addresses | yes | yes | |
| Create models | yes | from connections shared with them, or their own | |
| Assign models to others | yes | | |
| Make API keys for programs, such as a phone system | yes | for their own models and those they may use | |
| Use models, manage own devices | yes | yes | yes, assigned models only |

A builder may bring their own agent, STT and TTS, for example a friend who already runs them. Their addresses must be public ones with
HTTPS: otherwise s2s would contact anything on the home network for them. Checking the address when it's entered isn't enough, because a
name can point somewhere else later. So s2s gets a setting per connection, `public_only`, and checks where the name leads each time it connects.
A builder's own services can be used only in their own models. Of the shared ones, a builder sees only those an admin assigned to them.
Provider keys can be replaced but never read back, and are stored encrypted.

The tools server's two approvals stay: Authentik group first, then an admin here.

### One key per device, not per model
A key says which device it is and which models it may use; the device sends the model name. Losing one speaker then
means revoking one key. An unknown or forbidden name is refused with a clear error, never sent to another model.
The current `SERVER_API_KEY` keeps working and always gets the `.env` model, whatever name the client sends.

### A Hermes profile belongs to one person
The profile holds the memory, so two people sharing a model with that profile share a memory. The console warns before
that happens. Room speakers use the household profile `home`.

### Certificates
- Each model is `off`, `optional` or `required`. AVA and other phone systems use a model set to `off`.
- NPMPlus checks the certificate and passes on the result, as for the tools server.
- A phone uses the certificate it already has. s2s ties the key to the certificate's name (CN) at first use; after that
  the key alone is refused. The name survives renewal, and s2s reads the CA's revocation list itself.
- s2s can also issue certificates with the tools server's existing code, so a speaker needs to know only s2s.
- **SBCs don't need the root certificate.** They check the server's normal Let's Encrypt certificate. Only NPMPlus needs the
  roots. An SBC needs its own key and certificate.
- An SBC keeps its private key in a file readable only by its user, not in secure hardware as on the Pixel. If an SBC is
  stolen, revoke it.

### Changes reach open connections
Revoking a key closes its connections at once. Changing a model closes idle connections, so waiting speakers
reconnect with the new settings; a conversation in progress finishes first.

## Milestones

Each one ends with something you can test. Don't start the next until its "done when" is met.

### 0. Fix s2s first (release 0.7.1)
- Give every session its own copy of the settings (finding 1), with a test that connects many at once.
- Require the key for `/v1/sessions` and `/v1/usage` (2). Compare keys in constant time.
- Keep speech out of the log unless a debug setting is on (3).

**Done when:** the new tests pass, `/v1/sessions` refuses a request without a key, and the phone and speaker still work.

### 1. Prove several models at once (goal 1)
- Read models and keys from an optional `models.yaml`; without it, nothing changes.
- Support the standard `/v1/audio/speech` address, so OmniVoice and other OpenAI-compatible servers work.
- Test models: `skylar` with MiniMax and `home` with OmniVoice.
- Choose the model at connect time. Hermes mode, warm-up and request limits become per connection (5), and a
  waiting turn gives up with a spoken or visible error after a set time.
- Separate limits for connected devices (start at 12) and for simultaneous turns per service.
- Limit speaker names to those allowed for the model (4).
- Give each Hermes profile its own Device Tools key that reaches only that person's phones. Today one key reaches all.

Tests, in this order:
1. **Isolation, with stand-in services.** Each fake service returns text and sound that identify it. Many sessions connect,
   talk, interrupt and drop at random. Any wrong marker fails the test.
2. **Load on s2s alone**, with the same stand-ins: 1, 2, 4, 8 and 16 at once.
3. **Load on each real service alone**, to learn which one is behind finding 6.
4. **Everything together**: 1, 2, 3, 4 and 6 at once, about two minutes each.
5. **Real devices**: the GrapheneOS phone and the existing SBC on different models, talking at the same time, with
   simulated callers added.

**Done when:** no crossed marker in any run; s2s alone adds no noticeable delay at 8; with real services, 3 at once completes
at least 99% of turns, and first audio takes at most 1.5 times as long as for one caller.
If a real service misses that, we record its limit and decide whether to add capacity. It doesn't block the next milestone.

### 2. Management API and storage (goal 2)
- s2s: SQLite store for connections, models and keys, plus the management API and `UNIFIED_SYSTEM_ACCESS`.
- Device Tools Server and speaker-id: the same switch, with an API over what their pages already do.
- One written API contract in this repository ([API.md](API.md), drafted 2026-12-29), with a test that runs against all three parts.

**Done when:** each part passes its tests with the switch on and off, and a model can be added and a key revoked without a restart.

### 3. Certificates for realtime (goal 3)
- s2s checks and issues certificates as described above; NPMPlus gets the same three header lines as the tools server.
- The app presents its certificate on the realtime connection.

**Done when:** the Pixel's badge is green, the phone's key alone is refused, AVA still connects, and revoking the certificate
ends the connection within a minute.

### 4. Console (goal 4)
Reuses the tools server's sign-in, approval, roles, local login switch and look.
1. Sign-in, people, roles.
2. Connections, models, keys, and a **Test** button that tries each service of a model.
3. Phones and certificates from the tools server.
4. Voices from speaker-id: record your own, admins manage all.
5. Status: which parts are up, live sessions, recent failures. No transcripts.
6. One QR code for a phone: it carries a pairing code for the tools server and a setup code for s2s.

Existing phones and owners must carry over. Accounts match on Authentik's permanent ID, so first check that it is the same
for both applications.

**Menu (decided 2026-12-30).** Overview, Devices, Models, API keys, People. **Models** opens to three pages:
- **Realtime**: the models that devices and programs connect to.
- **Backend**: the services they're built from, in three groups: agents, speech to text and text to speech. Add, edit, replace a key, delete.
- **Speakers** (its own page since 2026-12-30, admins only): the people whose voice is recognized. The devices are always called room speakers.
  An admin can add someone who is with them: that person agrees on the admin's screen and records there. It needs no account
  and can be linked to one later, one voice per account. From then on only that person can add recordings. Others are invited.

**Devices** also lists the agents that may use phones, each with its own key for the tools server.

**API keys** are for programs that are neither a phone nor a room speaker, such as a phone system. In s2s they are ordinary keys; the
console remembers that they belong to no device. They need a model whose certificates are `off` or `optional`.

Light and dark follow the system, as on the tools server's page. The console's address is `encadence.example.com`, internal for now, port 8780.

**Design (2026-12-30, look and feel agreed):**
- **A device** is one row, joined from its s2s key and its phone in the tools server. They belong together when the key is tied to a
  certificate named after the phone; otherwise the console remembers the pair.
- **The setup code** belongs to the console, so s2s needs no change. The QR code holds the console's address and a code that works once,
  for 10 minutes. When the app sends the code, the console makes the s2s key and the tools-server pairing code at that moment and answers
  with both. No key is ever in the picture or stored in the console. Room speakers can use the same codes in Milestone 5.
  An admin also chooses which agents may use the phone; the console allows them as soon as it has paired.
- **Who may use a model, and which connections builders may use**, is kept in the console. The parts don't know roles, so every check
  is in the console.
- **Blocking and deleting** go on a list until each part has confirmed. Deleting blocks first, so nothing works while a part still refuses.
- **Takeover:** the console reads the tools server's people once and keeps their IDs. Until then nobody can sign in with single
  sign-on, because they'd get a second ID and lose their phones. The admin password works.

**Built so far** (`encadence/`, 35 tests, one more against the three real parts, and a run through the pages in a real browser): sign-in, people, roles,
blocking, deleting, takeover, devices, setup codes, agents, models, backend services, API keys, voices, activity and status, for all three
roles. Installed on 192.168.1.10 since 2026-12-30 and used with single sign-on. "Scan setup code" is in the Android app (PR #10, not yet
released): the Pixel, already paired, was set up again with one code, got its certificate, and talked and opened a map.

**Done when:** a new person is approved, gets a model and sets up a phone from one QR code without editing a file.

### 5. Room speakers (goal 5)
- The installer asks for the console's address and a setup code; model, key and certificate follow from that. `voiceagent enroll` does
  the same on a speaker that's already installed. Renewal is automatic.
- Built and tested locally on 2026-12-30 (branches `certificates` in agent-voice-assistant and `speaker-setup` here), then installed and confirmed the same day on the existing speaker.
  s2s hands out the certificate with the code from Milestone 3. It has `CA_KEY_FILE`, the CA has the provisioner `s2s`, and `home` is set to `optional`.
- Fresh install tested on 2026-12-30 in a clean Ubuntu 24.04 container (x86, with a stand-in console, s2s and CA): install, certificate,
  connection, update and uninstall all work. The ARM packages were only checked to exist. Not tested: real hardware from an empty SD card.
- Upstream parts, checked on 2026-12-30:

| Part | In use | Newest | Decision |
|---|---|---|---|
| sendspin-cpp | 0.10.0 | 0.10.0 | Updated and confirmed on the existing speaker. Needs Music Assistant 2.11 and pairing once; our name patch is gone |
| openai (Python) | 2.41 | 3.77.0 | Stay on version 2 (limited in `pyproject.toml`). Version 3 has nothing the speaker needs; its tests pass with it |
| openWakeWord | 0.6.0 | 0.6.0 | Nothing newer |
| XVF3800 tool | 2025-07-04 | the same | The installer gets exactly this version |
| XVF3800 firmware | 2.0.6 | 2.1.1 | Leave it, unless recording fails after USB resets (fixed in 2.0.10) |

**Done when:** a freshly installed SBC and the existing one both work with certificates, and music, ducking and wake words still work.

The library pin and the upstream updates don't depend on the other milestones, so they can be done at any point.

### 6. Release
Agreed on 2026-12-31, in this order:

1. **One installer** ([suite](suite/README.md)): prerequisites first, then a script that asks for the rest, writes `.env`, and builds
   and starts all parts from one Compose file. It also updates to new releases, makes backups and checks the setup. Built and tested on
   an empty machine.
2. **Releases** of every part, then the first one of the suite.
3. **A wiki** in this repository: getting started, configuration, device certificates and issuers in step-ca, reverse proxies (NPM, Nginx,
   Traefik, Caddy), managing each part in the console and on the command line, troubleshooting, and a short step-ca guide. The other
   repositories point to it.
4. **The app's page** with screenshots and animations, and a getting-started section for room speakers.

**Done when:** someone new to it gets from the prerequisites to a first conversation with only the wiki.

## Risks

- **Real services may be the limit**, not s2s. Milestone 1 shows this before any website is built.
- **The console can reach every part**, so it's the most valuable target. Management ports stay on the internal network,
  each part has its own key, and changes are logged with who made them.
- **Voiceprints are biometric data.** Keep the existing consent step, and delete them when a person is removed.
- **Too much at once.** Each part must still work alone after every milestone.

## Not included

Choosing the agent by recognizing the voice, usage billing, several s2s servers, and a Rust rewrite.

## Answered on 2026-12-29

- Shared room speakers use the Hermes profile `home`. It is unused so far, so it is also the second endpoint for tests.
- Builders can't enter their own server addresses. Changed on 2026-12-30: they can, at public addresses.
- s2s, speaker-id and OmniVoice run on 192.168.1.10; SSH access works.
