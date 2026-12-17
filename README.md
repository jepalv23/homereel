<div align="center">

# 🎬 HomeReel 🎬

<br>

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/runtime_dependencies-zero-2ea44f?style=for-the-badge)
![SQLite](https://img.shields.io/badge/storage-SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Cloud](https://img.shields.io/badge/cloud-none-8b1e3f?style=for-the-badge)

### 🍿 Point it at your movies. Get a library. Keep it forever. 🍿

A tiny command-line catalog for your home movie collection. Point it at the folder on your<br>
NAS, external drive, or media PC, and it builds a searchable library where you can<br>
track what you've watched and rate what you liked.

[**Features**](#-features) •
[**Quick start**](#-quick-start) •
[**Commands**](#-commands) •
[**Scanning**](#-scanning) •
[**Cleanup**](#-cleaning-up) •
[**Contributing**](#-contributing)

</div>

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🔎 Smart scanning
Scans folders recursively for video files, skipping samples, trailers, `Extras/` folders, hidden folders, NAS clutter (`@eaDir`, `#recycle`) and tiny files.

</td>
<td width="50%" valign="top">

### 🧠 Title detective
Guesses title and year from messy filenames, including `{edition-...}` / `[YTS]` tags, release noise and folder-per-movie layouts.

</td>
</tr>
<tr>
<td valign="top">

### 🧭 Survives remounts
If your NAS comes back under a different path, a re-scan recognises the same files and keeps your ratings and watch history.

</td>
<td valign="top">

### 🛡️ Safe cleanup
`prune` flags missing files first and only deletes after a grace period, so an unmounted drive can't wipe your library.

</td>
</tr>
<tr>
<td valign="top">

### ⭐ Your taste, tracked
Search, filter (watched / unwatched / minimum rating), sort, mark watched and rate 1–5. Includes library stats.

</td>
<td valign="top">

### 🔒 Yours alone
Everything lives in a local SQLite file, with no server and no cloud. Export to CSV or JSON, or print to stdout for piping.

</td>
</tr>
</table>

<div align="center">

**🎞️ From chaos to cinema**

`Dune.Part.Two.2024.2160p.WEB-DL.mkv`  ➜  ***Dune Part Two (2024)***

</div>

```mermaid
flowchart LR
    A[("💾 NAS / drive / media PC")] -->|scan| B{{"🧠 Title + year guesser"}}
    B --> C[("🗄️ Local SQLite file")]
    C --> D["📋 list / show / stats"]
    C --> E["⭐ watch / rate"]
    C --> F["📤 CSV / JSON export"]
```

## 🚀 Quick start

> [!NOTE]
> You need **Python 3.9 or newer**. HomeReel has zero runtime dependencies.

```bash
git clone https://github.com/YOUR-USERNAME/homereel.git
cd homereel
pip install -e .

homereel scan /mnt/nas/movies    # lights, camera...
homereel list                    # ...action!
```

## 🎥 Sneak preview

```console
$ homereel list
[ ]    4  Anora (2024)
[ ]    1  Barbie (2023)  ****
[ ]    2  Dune Part Two (2024)
[ ]    3  Everything Everywhere All at Once (2022)
[x]    5  Oppenheimer (2023)  *****

$ homereel stats
Movies:  5
Watched: 1 (4 to go)
Average rating: 4.5/5
Storage: 10.0 KB
```

IDs are assigned in the order movies are first scanned and never change.

## 🎛️ Commands

### 📥 Build your library
```bash
homereel scan /mnt/nas/movies            # safe to run again; no duplicates
homereel scan /mnt/nas/movies --dry-run  # preview, saves nothing
```

### 📚 Browse it
```bash
homereel list
homereel list --search dune
homereel list --unwatched --sort year --reverse
homereel list --watched --min-rating 4
homereel show 3                          # everything known about one movie
```

### ⭐ Track your viewing
```bash
homereel watch 5
homereel rate 5 5
homereel unwatch 5
```

### 🧹 Housekeeping
```bash
homereel stats
homereel prune --dry-run                 # see what's missing, change nothing
homereel prune                           # flag missing files; delete after 30 days
homereel remove 4                        # drop one entry (never deletes the file)
homereel export movies.csv
homereel export movies.json
homereel export - --format json | jq '.[].title'
```

### 🌐 Options that work with every command

| Option | Meaning |
|:-------|:--------|
| `--db FILE` | Use a different database file (or set the `HOMEREEL_DB` environment variable) |
| `-q`, `--quiet` | Only print results and errors (handy for cron) |
| `-v`, `--verbose` | Also show what was skipped and why (printed to stderr) |

> [!TIP]
> You can also run it without installing: `python -m homereel list`

## 📡 Scanning

By default, files smaller than **50 MB** are ignored (samples, trailers, extras). Unreadable files or folders are reported as warnings and never abort the scan.

<details>
<summary><b>⚙️ Size limits and symlinks</b></summary>
<br>

Change the size limit with `--min-size MB` (`--min-size 0` disables it). Symlinked folders are not followed unless you pass `--follow-symlinks`.

</details>

<details>
<summary><b>📁 Generic filenames and multi-part movies</b></summary>
<br>

Filenames like `movie.mkv` take their title from the folder (`Anora (2024)/movie.mkv`). Only the first disc of multi-part files (`Movie.CD1.avi`, `Movie.CD2.avi`) is cataloged.

</details>

### 🧭 If your NAS mounts somewhere new

Just scan the new location. HomeReel matches files by size plus a fingerprint of their first and last 64 KB, so the entry is *moved* instead of duplicated:

```console
Found 1 video file(s), 0 new, 1 moved.
```

> [!IMPORTANT]
> Upgrading from v0.1? Run `homereel scan` once on your usual folder first, so existing entries get fingerprints.

## 🧹 Cleaning up

`homereel prune` **never deletes on the first run.**

```mermaid
flowchart LR
    A["File disappears"] -->|prune| B["Marked (missing)"]
    B -->|file reappears| C["✅ Restored automatically"]
    B -->|missing over 30 days| D["🗑️ Removed after confirmation"]
```

| Flag | What it does |
|:-----|:-------------|
| `--dry-run` | Preview only |
| `--grace-days N` | Change the 30-day grace period |
| `--purge` | Remove missing entries immediately |
| `--yes` | Skip the confirmation prompt (needed in cron) |
| `--force` | Override the all-missing safety guard |

Missing entries are marked `(missing)` in `list` and `stats`.

> [!WARNING]
> As a last guard, HomeReel refuses to delete anything when *every* entry is missing, which almost always means the drive isn't mounted. `--force` overrides this.

## 🚦 Exit codes

| Code | Meaning |
|:----:|:--------|
| `0` | Success |
| `1` | An error or "not found" (message on stderr) |
| `2` | Invalid command line |
| `130` | Interrupted |

## 🧪 Running the tests

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

## 🏗️ Project layout

```text
homereel/
├── homereel/       application code (scanner, db, cli)
├── tests/          pytest tests
├── SPECS.md        requirements, data model, design decisions, roadmap
└── CHANGELOG.md    what changed in each version
```

## 🤝 Contributing

Issues and pull requests are welcome. Please add a test for any new behavior.

---

<div align="center">

### 🎬 THE END 🎬

*No clouds were harmed in the making of this catalog.*

[⬆ Back to the top](#-features)

</div>
