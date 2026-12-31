<p align="center"><img src="docs/banner.png" alt="enCadence Console" width="100%"></p>

# enCadence console

The admin and user website of the enCadence Voice System. It manages people, devices, models and keys across three programs that
also work without it: speech2speech, speaker-id and the Device Tools Server.

- **Admins** manage everything and everyone.
- **Builders** make their own realtime models and API keys, from their own services and the shared ones an admin gives them.
- **Users** manage their own devices and voice.

People sign in with single sign-on, and an admin approves each of them once.

## Install

It needs Docker, a reverse proxy with HTTPS, and `UNIFIED_SYSTEM_ACCESS=True` in the parts it manages (`SPEAKER_ID_UNIFIED_ACCESS=True`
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
