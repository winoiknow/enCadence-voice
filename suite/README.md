# The suite: everything in one installation

For people who work on enCadence. To install it, see the [wiki](https://github.com/winoiknow/enCadence-voice/wiki).

| File | What it is |
|---|---|
| `install_encadence_suite.sh` | Downloads a release into an empty folder and starts its setup |
| `encadence` | Setup, updates, backups, certificates and checks. `./encadence help` lists the commands |
| `compose.yaml` | The four parts. **It names the exact version of each**, so it also is the list of what belongs together |
| `compose.gpu.yaml` | Added when voice recognition runs on an NVIDIA card |
| `compose.phone-helper.yaml` | Experimental and optional: the model for autopilot on phones, on an NVIDIA card |
| `defaults/s2s.env` | Settings for conversations. People's own values go in `s2s.env`, which wins |
| `proxy/` | Settings for four reverse proxies, filled in by `./encadence proxy`. `cert\|` marks lines for device certificates, `invite\|` those for voice invitations |
| `step-ca/` | Templates for the CA, copies of those in the parts' repositories |

Docker builds each part straight from its version tag on GitHub. Nothing comes from a registry, except the base images.

## Make a release

1. Release the parts that changed, each in its own repository, with a tag such as `v0.9.0`.
2. Put those versions in `compose.yaml`, in the image name **and** the address. The console's version is the suite's version.
3. Run the tests below.
4. Tag this repository, run `suite/release.sh <folder>`, and attach the three files it makes to the release on GitHub.

`./encadence update` takes the release marked "latest". The new version's own script does the update, so it can also move settings.
If the new version doesn't start, the old one comes back with its data from just before.

## Test it

These need a Linux machine with Docker that has nothing else of enCadence on it, such as a virtual machine. They install from the code on
your computer, not from GitHub, with the repositories `speech2speech` and `Device-Tools-Server` next to this one.

```sh
suite/tests/sync.sh you@test-machine                                    # copies the code and makes four test releases
ssh you@test-machine 'bash code/enCadence-voice/suite/tests/all.sh'     # about 10 minutes, plus the first build
```

| Part of `all.sh` | What it tests |
|---|---|
| `first.txt`, `second.txt` | Setup, with typing mistakes, by `person.py`, which types like a person |
| `updates.sh` | An update that works, one that can't be built, and one that damages its data |
| `certificates.sh` | Device certificates from a real step-ca, through real Nginx, Caddy and Traefik, and attempts to forge them |
| `load.sh` | Simultaneous conversations, with stand-ins for the AI services |
| `rest.sh` | Signing in, removing, bringing back, other answers, deleting |

`autopilot.sh` is separate, since it downloads 8 GB: it adds the optional model and lets it read a picture, also without an NVIDIA card.
