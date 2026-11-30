# Installation and configuration

## Requirements

- Python 3.10 or later. Project metadata currently declares Python 3.10–3.13.
- Git for cloning the repository and workflows that require repository access.
- Network access for dependency installation, tool downloads, and third-party checks.
- Optional integrations may have additional dependencies.

## Install from source

Linux/macOS:

```bash
git clone https://github.com/Anzo52/osintbeast.git
cd osintbeast
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python src/main.py
```

Windows PowerShell:

```powershell
git clone https://github.com/Anzo52/osintbeast.git
cd osintbeast
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python src/main.py
```

If PowerShell blocks activation, call the virtual environment's interpreter directly: `.venv\Scripts\python.exe -m pip install -r requirements.txt` and `.venv\Scripts\python.exe src\main.py`.

## Optional integrations

Holehe is included in the standard dependency set. Maigret, Helix, and Sherlock are optional extras. From a source checkout, install the integrations you intend to use:

```bash
python -m pip install -e ".[maigret]"
python -m pip install -e ".[helix]"
python -m pip install -e ".[sherlock]"
```

Combine extras when needed, for example `python -m pip install -e ".[maigret,helix,sherlock,mysql]"`. The `mysql` extra installs the PyMySQL driver. Development dependencies are covered in [Development](DEVELOPMENT.md).

## Run and initialize

From a source checkout, run `python src/main.py`. After installing the package, use the `osintbeast` console command or `python -m main`. With no subcommand, the interactive menu starts.

Initialize the database from the menu or run:

```bash
osintbeast init-db
```

## Platform support

The interactive CLI and local SQLite storage are designed for supported Python platforms. Installed-package database paths follow platform conventions; see [Database](DATABASE.md).

The background-run browser interface is intended for Linux, single-host deployments using local storage that supports atomic rename, durable fsync, and restrictive file permissions. Its database and run-outcome spool must be on the same host. Windows and multi-host/distributed deployment of the background service are not supported. The standalone HTTP API is loopback-only and is not a production network service.

## Downloaded tools

The CLI downloads registered repositories into `tools/<tool-name>` by default. A custom destination can be selected in the menu or passed to `osintbeast install TOOL --path DIRECTORY`. Only registered, reviewed repository URLs are accepted. Binary tools such as Amass require manual installation; OSINT Beast does not provide an Amass run integration.

Next: [User guide](USER-GUIDE.md), [Database](DATABASE.md), [Security](SECURITY.md).
