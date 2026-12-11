# Django requirements

Pinned Python dependencies, compiled with pip-tools.

| File | Contains | Installed by |
|---|---|---|
| `requirements.in` | Packages the app needs everywhere | Heroku (through the root `requirements.txt`), local Docker image, CI |
| `dev-requirements.in` | Dev and test tools (pytest, pylint, black, pip-audit) | Local Docker image, CI |

`dev-requirements.in` starts with `-c requirements.txt`, so any package in both files resolves to the same version.

Edit the `.in` files, never the `.txt` files. Commit both together.

## Updating dependencies

```bash
inv pip-compile                                                # compile without changing existing pins
inv pip-compile --package lxml                                 # upgrade one package to its latest version
inv pip-compile --package lxml==6.1.0                          # set one package to an exact version
inv pip-compile --package "lxml --upgrade-package soupsieve"   # upgrade several in one run
inv pip-compile --upgrade                                      # upgrade everything
```

Each run compiles both `requirements.in` and `dev-requirements.in`. Run `inv build` afterwards so the containers pick up the new versions.

## Checking for vulnerabilities

```bash
inv pip-audit
```

Audits `requirements.txt` and `dev-requirements.txt`. Each file is audited even if the other has findings, so read the whole output. Fix a finding with `inv pip-compile --package <name>==<fixed version>`, then rerun the audit.

## Things to know

- The task only accepts one `--package`. For several packages, chain `--upgrade-package` inside one quoted string, as shown above.
- Don't pass `>=` or `<` on the command line. The command runs through a shell, so they're treated as redirects. Put floors and caps in the `.in` file instead.
- Prefer floors (`>=`) over exact pins (`==`) in `.in` files. The `.txt` files already pin exact versions, and exact pins in `.in` block future upgrades.
- Leave a comment next to any cap (`<`) explaining why, so it can be lifted later.
- pip-compile keeps existing pins where it can. If an upgrade doesn't move a package, check whether another pin is holding it back, and add that package with `--upgrade-package`.
- The compile runs inside the Django image, so the Python version in that image decides what resolves. After a Python upgrade, rebuild the image and recompile.