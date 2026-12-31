# Management API, version 1

How the enCadence console talks to speech2speech (s2s), the Device Tools Server and speaker-id. Agreed on 2026-12-29;
the s2s part is being built. [PLAN.md](PLAN.md) explains why each part gets its own API.

- [The short version](#the-short-version)
- [Rules for every part](#rules-for-every-part): switch, keys, format, people
- [s2s](#s2s), [Device Tools Server](#device-tools-server), [speaker-id](#speaker-id)
- [Order of work](#order-of-work) and [decisions](#decided-on-2026-12-29)

## The short version

- Each part gets a second, internal port with the same kind of API. Phones and speakers never use it.
- The **console** knows people and their roles, and checks who may do what. The **parts** do what the console says, and check
  that each request makes sense.
- Every part keeps running on what it has stored when the console is down.
- Passwords and keys can be put in or replaced, never read back.

| Part | Address | Now does this through |
|---|---|---|
| s2s | `http://…:8766/manage/v1` | `models.yaml` and a restart |
| Device Tools Server | `http://…:8773/manage/v1` | its admin page |
| speaker-id | `http://…:9101/manage/v1` | its enroll page |

The three ports are free on 192.168.1.21 and 192.168.1.36.

## Rules for every part

### The switch

| Setting | Meaning |
|---|---|
| `UNIFIED_SYSTEM_ACCESS` | `False` (default): the port stays closed. `True`: the API is on |
| `MANAGEMENT_API_KEY` | At least 32 characters, different for each part. Without it, `True` refuses to start |
| `MANAGEMENT_BIND` | Host address for the port; `127.0.0.1` unless set |

**The switch opens and closes the API; it never changes which data is used.** Otherwise, turning it off could bring back an old
file with keys you had since revoked.

With `True`, the tools server's and speaker-id's own pages accept only their emergency local login, if that's turned on. People
sign in to the console instead.

### Signing in

Every request needs both headers. Only `/health` is open.

```
Authorization: Bearer <management key>
Acting-Person: <person ID, or "system" for the console itself>
```

The part writes the person's ID to its log with each change. It doesn't check their role, because the console already has. So
**a management key gives full control of that part**.

Never publish these ports. The API uses plain HTTP, so between two machines it must go through NPMPlus with HTTPS, on a name
that only the internal network can reach.

### Format

- JSON both ways. Times are UTC, like `2026-12-30T03:14:51Z`. Activity adds fractions of a second,
  so that pages don't overlap. The one exception to JSON is audio, which is uploaded as a file.
- The part gives each item an `id` that never changes. Names can change.
- Lists come as `{"items": […]}`. Activity comes in pages: `?limit=50&before=<time>`, and `"more": true` if there are earlier ones.
- `GET` reads, `POST` adds, `PATCH` changes only the fields sent, `DELETE` removes.
- New fields may be added to version 1, so the console ignores fields it doesn't know. Anything that would break the console
  becomes `/manage/v2`.

**Two admins at once.** Each item has a `revision`. A `PATCH` must send the one it read. If someone changed the item since then,
the answer is `409 changed`, and the console shows the newer version instead of overwriting it.

**Lost answers.** Repeating a `PATCH` or `DELETE` does no harm. Names are unique within their list, so repeating a `POST` gives
`409 name_taken`, not a second copy. Pairing codes and invitations are the exception: a lost one expires by itself. Phones may share a name.

**Secrets.** An answer says `"has_api_key": true`, never the key. In a `PATCH`, leaving `api_key` out keeps it, and `null` removes
it. A key the part makes itself, such as a device's, appears once in the answer to the request that made it.

### Errors

```json
{"error": {"code": "in_use", "message": "Used by the models skylar and home.", "field": null, "items": ["m_1", "m_2"]}}
```

`message` can be shown to a person as it is. It never contains a secret.

| Status | Codes |
|---|---|
| 400 | `invalid`: `field` says which one |
| 401 | `unauthorized`: missing or wrong management key |
| 404 | `not_found` |
| 409 | `changed`, `name_taken`, `in_use` |
| 429 | `too_many`: only for tests |
| 502 | `service_failed`: the CA or another service behind the part didn't do its job |

### In every part

| Request | What it does |
|---|---|
| `GET /health` | `{"ok": true}`, without a key |
| `GET /about` | Name and version of the part, and a list of what it supports |
| `GET /status` | Whether it works, with one line per check, for example "speaker-id answers" |
| `PUT /people/{id}` | `{"blocked": true}` or `false` |
| `DELETE /people/{id}` | Deletes everything the person owns in this part |

### People and what they own

A phone, key, voice, connection or model has an `owner`: a person's ID, or `null` for the household. Names, email addresses and
roles stay in the console.

- **Blocking** stops everything the person owns, at once: their device keys, their phones and the recognition of their voice.
  Nothing is deleted, and unblocking brings it back.
- **Deleting** is final. It's refused with `in_use` while someone else's model uses one of their connections or someone else's key
  uses one of their models.
- The console repeats both until every part has confirmed, and shows which part hasn't.

People already known to the Device Tools Server keep their ID there as their ID everywhere, so existing phones keep their owners.

## s2s

s2s has no management today, so this part is the most work.

### Where it's stored

A SQLite file in the data folder. At the first start with `UNIFIED_SYSTEM_ACCESS=True`, s2s copies `models.yaml` into it. After that it
uses only the database and says so in its log. The current keys and models keep working.

- Device keys are stored as hashes.
- Provider keys (Hermes, MiniMax and so on) are encrypted with `S2S_SECRETS_KEY` from `.env`. Back that up separately: without it, they
  have to be entered again.
- `SERVER_API_KEY` stays in `.env` and always gets the `.env` model, as now.
- If the console is down, commands on the server can list and revoke device keys.

If `UNIFIED_SYSTEM_ACCESS` has never been `True`, there is no database, and `models.yaml` works as it does now.

### Connections

One LLM, STT or TTS service.

| Request | What it does |
|---|---|
| `GET`, `POST /connections` | List or add |
| `GET`, `PATCH`, `DELETE /connections/{id}` | `DELETE` is refused while a model uses it |
| `POST /connections/{id}/test` | Tries it with a short text or sound |

```json
{
  "id": "c_7f3a", "revision": 4, "name": "omnivoice", "owner": null,
  "type": "openai-tts", "url": "http://192.168.1.10:8008", "has_api_key": true,
  "model": "tts-1", "path": "/v1/audio/speech", "sample_rate": null,
  "max_concurrent": 4, "max_wait_s": 10, "timeout_s": null, "public_only": false
}
```

`type` and the fields for each type are those of `models.yaml`. The type can't be changed later.

**`public_only`** makes s2s reach the service only over `https://` or `wss://`, at an address on the internet, and check that each time it
connects. The console sets it on every service that a builder adds. `/about` lists `public_only` under `supports` when s2s can do this.

**Changing `url` requires sending the `api_key` again.** Otherwise someone could point a connection at their own server and receive the
saved key.

A test answers with `{"ok": true, "ms": 570, "detail": "Made 2.9 seconds of speech."}`. A failed test is also a normal answer, with `"ok": false`
and the reason. For a voice no model uses yet, send `{"voice": "…"}`. Testing a Hermes connection leaves a short chat in that profile.

### Models

What a device talks to.

| Request | What it does |
|---|---|
| `GET`, `POST /models` | List or add |
| `GET`, `PATCH`, `DELETE /models/{id}` | `DELETE` is refused while a key lists it |
| `POST /models/{id}/test` | Tests all three services, with one result for each |

```json
{
  "id": "m_19c2", "revision": 2, "name": "home", "owner": null,
  "llm": "c_02bd", "stt": "c_9e10", "tts": "c_7f3a",
  "voice": "stephen", "speed": 1.0, "stream_batch_sentences": null,
  "speakers": "all"
}
```

`name` is what devices send. Renaming a model means changing it on the devices that name it.

`speakers` says whose names the LLM may be told: `"all"`, or a list of voice IDs or names. The console sends IDs, so that renaming a
voice doesn't change who a model may know about.

`certificates` is `off`, `optional` or `required`. Anything but `off` is refused until certificates are set up on s2s.

### Device keys

| Request | What it does |
|---|---|
| `GET`, `POST /keys` | List or add; `POST` answers with the new `key`, once |
| `GET`, `PATCH`, `DELETE /keys/{id}` | `DELETE` ends the device's connections at once |
| `POST /keys/{id}/replace` | Makes a new key; the old one stops at once |
| `DELETE /keys/{id}/certificate` | Lets the device in with its key alone once more |

```json
{"id": "k_55e1", "revision": 1, "name": "Kitchen speaker", "owner": null, "models": ["m_19c2"], "last_used": "2026-12-30T02:53:06Z", "certificate": null}
```

`certificate` is `{"name", "serial", "since"}` once the key is tied to one.

A device that doesn't name a model gets the first in the list.

### Sessions

| Request | What it does |
|---|---|
| `GET /sessions` | Who is connected now: key, model, state, since when, turns. Never what was said |
| `DELETE /sessions/{id}` | Ends one |
| `GET /usage` | Totals since the start |

### When a change takes effect

| Change | Open connections |
|---|---|
| Key deleted or replaced, person blocked, model taken from a key | Closed at once |
| Model or connection changed | Closed once nothing has been said for 30 seconds, so a conversation isn't cut off. The device reconnects with the new settings |
| New connection, model or key | Usable at once |

## Device Tools Server

Everything here already exists behind its admin page, except blocking a phone, which is new.

| Request | What it does |
|---|---|
| `GET /phones`, `GET /phones/{id}` | Name, owner, model, app version, online, last seen, allowed tools, certificate, assistants |
| `PATCH /phones/{id}` | Name, owner or allowed tools |
| `DELETE /phones/{id}` | Removes and disconnects it |
| `DELETE /phones/{id}/certificate` | Lets it get a new certificate |
| `GET`, `POST /pairings` | Codes waiting to be used; `POST` takes name, owner and tools, and answers with the code and QR code |
| `DELETE /pairings/{id}` | Cancels a code |
| `GET`, `POST /assistants` | List or add; `POST` answers with the new `key`, once |
| `PATCH`, `DELETE /assistants/{id}` | Name and phones, or remove |
| `POST /assistants/{id}/replace` | Makes a new key; the old one stops at once |
| `GET /activity` | Tool, phone, assistant and outcome. `?phone=` and `?owner=` narrow it down |
| `GET /ca`, `POST /ca/test` | State of the certificate setup, and the full test |
| `GET /people` | People it knows from its own sign-in, with the provider's permanent ID (`issuer`, `subject`). Read once, when the console takes over |

`/about` also lists the `tools` a phone can have. A blocked phone keeps its pairing and reconnects within about a minute of being
unblocked. **No access** on the admin page now blocks phones too.

`?owner=` gives only what happened since the phone got that owner, as the admin page does now.

## speaker-id

| Request | What it does |
|---|---|
| `GET`, `POST /voices` | List or add: name, language, owner and consent. Names are unique, ignoring case |
| `GET`, `PATCH`, `DELETE /voices/{id}` | Name, language or owner; `DELETE` also removes its recordings |
| `POST /voices/{id}/samples` | Uploads a recording as a file. Unusable ones are refused with the reason |
| `POST /voices/test` | Uploads a recording; answers whose voice it is and how sure |
| `GET`, `POST /invites`, `DELETE /invites/{id}` | Invitations by email, for people without an account |

New here: owners, renaming a voice, blocking one, and deleting its recordings along with it.

speaker-id's settings are named `SPEAKER_ID_UNIFIED_ACCESS`, `SPEAKER_ID_MANAGEMENT_API_KEY` and `SPEAKER_ID_MANAGEMENT_BIND` in `.env`, because it shares
that file with s2s. A blocked voice comes out as "unknown".

**Consent.** A voiceprint is biometric data. A new voice needs `"consent": {"given_by": "<person ID>"}`, stored with the time. In the console,
people consent for themselves. Someone without an account consents on the page of their invitation, or in person on an admin's
screen; `given_by` is then `in-person:<the admin's ID>`.

## Order of work

1. **s2s**, on its own branch: database, import, API, then changes without a restart.
2. **Device Tools Server**, then **speaker-id**: mostly a new door to what's there.
3. **One test for all three**, kept in this folder. It checks the shared rules on each part: wrong key, lost answers, two admins at
   once, secrets that never come back, blocking and deleting.

After each step you can test it alone, and an installation that never turns the switch on works as it does today.

## Decided on 2026-12-29

1. **The console runs on 192.168.1.21**, next to s2s and speaker-id. Provider keys then never cross the network, and only the tools
   server on 192.168.1.36 needs HTTPS through NPMPlus.
2. **Blocking someone also stops their phones.** Until now the tools server kept them working until an admin removed them.

## Left for later milestones

- Room speakers with several models choose one in their own configuration.
- Listing the voices a TTS service offers. Until then, the console asks for the voice's name.
