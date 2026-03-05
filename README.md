# internship_tracker

automates daily diary entry creation on the edy365 internship portal. logs in, checks if today already has 8 credit hours recorded, fetches live plan data, and creates the required records.


## requirements

- linux (x86_64)
- git
- [uv](https://docs.astral.sh/uv/getting-started/installation/) — python package and project manager
- a valid edy365 account


## setup

### 1. install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.local/bin/env
```

verify:

```bash
uv --version
```


### 2. clone the repository

```bash
git clone https://github.com/adamDucken/internship_tracker.git
cd internship_tracker
```


### 3. install dependencies

uv will automatically create a virtual environment and install all dependencies from `pyproject.toml`:

```bash
uv sync
```


### 4. install playwright browsers

```bash
uv run playwright install chromium
```


### 5. configure credentials

copy the example env file and fill in your details:

```bash
cp env.example .env
```

open `.env` and set your credentials:

```
EDY365_EMAIL=your_email@gmail.com
EDY365_PASSWORD=your_password
```


## usage

run for today (visible browser window):

```bash
uv run run_today.py
```

run headless (no browser window):

```bash
uv run run_today.py --headless
```

dry run — plan only, no records created:

```bash
uv run run_today.py --dry-run
```


## how it works

1. logs in to `portal.edy365.com`
2. checks the diary table — if today already has 8 credit hours logged, exits early
3. opens the "create record" modal to fetch live plan item data from the edy365 api
4. computes which records to create (8 credit hours / day, 1 credit hour = 40 min, starting at 08:00)
5. submits each record through the portal
6. reloads the table and verifies all records were saved correctly


## project structure

```
internship_tracker/
├── run_today.py      # main automation script
├── pyproject.toml    # project metadata and dependencies
├── env.example       # example environment variables
└── .env              # your credentials (git-ignored)
```


## notes

- if a run fails, a screenshot is saved to the working directory (`error_screenshot.png` or `verify_failed.png`) for inspection
- if you want to edit the comment go to run_today.py and on line 41 edit DEFAULT_COMMENT constant 
- the script only runs on weekdays; no records are created for saturdays or sundays
