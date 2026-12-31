<p align="center"><img src="docs/banner.png" alt="enCadence: your own voice assistants" width="100%"></p>

# enCadence

A voice assistant for your home or team that runs on your own server. Talk to it from your phone or from a speaker in the room. You choose
the AI and the voices, and one website manages people, devices and keys.

**[Read the guide](https://github.com/winoiknow/enCadence-voice/wiki)** · **[Before you start](https://github.com/winoiknow/enCadence-voice/wiki/Before-you-start)** · **[Family guide](https://github.com/winoiknow/enCadence-voice/wiki/Family-guide)** · **[Troubleshooting](https://github.com/winoiknow/enCadence-voice/wiki/Troubleshooting)**

## Install everything

Once your DNS names and reverse proxy are ready ([what you need](https://github.com/winoiknow/enCadence-voice/wiki/Before-you-start)):

```sh
mkdir encadence-voice && cd encadence-voice
curl -fsSLO https://github.com/winoiknow/enCadence-voice/releases/latest/download/install_encadence_suite.sh
bash install_encadence_suite.sh
```

It asks a few questions, then builds and starts the four server parts. Later, `./encadence update` updates them together.

| Part | What it does |
|---|---|
| Console (this repository) | The website where you manage everything |
| [speech2speech](https://github.com/winoiknow/encadence-speech2speech) and speaker-id | Conversations, and recognizing who is talking |
| [Device Tools Server](https://github.com/winoiknow/encadence-device-tools) | Lets your AI use phones: calls, texts, maps, music |
| [Voice Assistant for Android](https://github.com/winoiknow/encadence-mobile-assistant) | "Hey Jarvis" on your phone |
| [Room speaker](https://github.com/winoiknow/encadence-smart-speaker) | A small computer with a microphone and a speaker |

## The console

<img src="docs/console.png" alt="The console: what is running, and who is connected" width="720">

- **Admins** manage everything and everyone.
- **Builders** make their own realtime models and API keys, from their own services and the shared ones an admin gives them.
- **Users** manage their own devices and voice.

People sign in with single sign-on, and an admin approves each of them once.

## Install only the console

For when you run the other parts yourself. It needs Docker, a reverse proxy with HTTPS, and `UNIFIED_SYSTEM_ACCESS=True` in the parts it manages (`SPEAKER_ID_UNIFIED_ACCESS=True`
for speaker-id).

```sh
cp .env.example .env && chmod 600 .env    # then fill it in
docker compose build
docker compose run --rm console set-admin-password
docker compose up -d
```

Point the reverse proxy at port 8780. Never publish the parts' management ports on the internet.

When it first reaches the Device Tools Server, the console takes over the people it knows, so that everyone keeps their phones. Until then
only the admin password works.

All data is in the `data` volume. Setup codes are kept only in memory: after a restart, make a new one.

## More

- [PLAN.md](PLAN.md): what is being built, in which order, and why
- [API.md](API.md): how the console talks to the other programs
- [tests/README.md](tests/README.md): how to run the tests

Each program keeps its own repository. The shared tests expect them next to this folder.

## License

Apache 2.0, see [LICENSE](LICENSE). © 2026 winoiknow (Eric Alborn, Anteon Group).
