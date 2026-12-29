# PML Studio

The PML lab's desktop app (package `imgui_lab4_interface`): open imaging data in mbo, copy data to BioHPC with Lab4
metadata, register recordings in the Lab4 database, and watch the CPU, memory, GPUs and programs on this computer. Built on [imgui-bundle](https://github.com/pthom/imgui_bundle) and
[imgui_data_loader](https://github.com/FlynnOConnell/imgui_data_loader).

<p align="center">
  <a href="docs/screenshots/transfer.png"><img src="docs/screenshots/transfer.png" width="32%" alt="Transfer: two sources, a new BioHPC folder and the recording's Lab4 metadata"></a>
  <a href="docs/screenshots/browse.png"><img src="docs/screenshots/browse.png" width="32%" alt="Browse storage: a session folder on BioHPC with its datasets and a .mesc's metadata"></a>
  <a href="docs/screenshots/results.png"><img src="docs/screenshots/results.png" width="32%" alt="Results: each recording's units with their runs and result files across machines"></a>
</p>
<p align="center">
  <sub>Transfer · Browse storage · Results, with made-up data. More in <a href="docs/screenshots">docs/screenshots</a>.</sub>
</p>

## Install

```bash
git clone https://github.com/FlynnOConnell/imgui_lab4_interface.git
cd imgui_lab4_interface
uv sync
uv run studio   # or lab4
```

## Links

- [Lab docs](https://doc.memorylongevity.org/)
- [Lab4 docs](https://lab4.memorylongevity.org/)
- [Lab4 workspace](http://server.memorylongevity.org): sign in with GitLab and download your credentials
- [Screenshots](docs/screenshots): [Overview](docs/screenshots/overview.png), [Transfer](docs/screenshots/transfer.png),
  [Browse storage](docs/screenshots/browse.png), [Results](docs/screenshots/results.png),
  [Settings > Machines](docs/screenshots/settings-machines.png)

## Use

1. **Open data** (Overview) replaces mbo's file selection window. **Open file**, **Open folder** or a pasted path
   opens in the viewer for what it holds, the same one Browse and Results use (table below): masknmf results and ROICaT
   runs in the masknmf viewer, everything else in the Studio viewer (mbo). The line under a pasted path names the
   viewer. **Open with** instead picks a Studio mode (ROI drawing, vnoiser curation, stack annotation, metadata, the
   `.mesc` trace dashboard) or one viewer for everything. The last five paths are under **Recent**.
1. **Sign in to Lab4** (header button) only to register recordings or edit them. Download your credentials from the
   Lab4 workspace and save them as `~/.lab4/secrets.json` (or set `LAB4_SECRETS_PATH`). Transfers, Browse, Results
   and metadata files work without it.
2. **Settings.** **Save** writes them to `~/.imgui_lab4_interface/settings.json`.
   - *Connection*: a mounted share (e.g. `X:\` showing `/biohpc`) or ssh (an alias or `user@host`, keys set up).
     With no mount root set, a single `/biohpc` mount found on this machine is used; with none, ssh to
     `lab-research`, the lab server alias pml_utilities uses. **Detect** lists mounts.
   - *Destinations*: the folders Transfer offers while signed out of Lab4. Signed in, you save only in your Lab4
     folders, which an owner or superuser edits on the website (**User folders**).
   - *Pages*: the pages in the rail. Beta pages (Human slices) are incomplete and start off.
   - *Machines*: the computers Results catalogs (this one, lab machines, home computers). Each is reached as
     *this computer*, *mounted here* (a local folder showing one of its folders, e.g. `~/pml-w1` showing
     `/home/fo`), or *ssh* (listed only), with the folders to catalog in its own paths.
   - *Viewers*: the `mbo` and `masknmf` commands, on `PATH` or full paths.
   - *Processing*: the ssh host jobs are submitted through (a BioHPC login node, `biohpc` by default), GPU
     partition, GPUs, email, and the pipeline folder
     (`~/repos/pml_utilities/hpc/asap7`; see its README).
   - *Environment*: the packages of the pml_envs environment the window runs from, against the suite on pml_envs
     `main`: installed, the pin after an update, and whether each is current, has an update, or was installed by
     hand (another branch, a checkout). It also shows the torch build and whether it sees CUDA, and the other
     programs running from the environment. **Update and restart** lists the changes, asks, then closes the
     window, syncs and opens it again; packages the suite does not name stay installed, and builds installed by
     hand go back to the released ones. The header shows **update** while one is waiting. A window run from a
     checkout's own `.venv` has no environment to update and says so.

   Paths are always BioHPC paths (`/biohpc/data2/...`), as Lab4 stores them, and a machine's own paths for a machine.
3. **Transfer.**
   1. *Sources*: add files or folders.
   2. *Destination*: type a BioHPC folder or **Browse...**. A missing folder is made when its parent exists.
   3. *Metadata*: the Lab4 key (experimenter, experiment group, subject, session start, device), label, weight,
      notes and extra fields. Signed in, the choices come from Lab4. A new subject asks for its Subject fields.
   4. *Processing*: tick **Process .mesc units overnight** to run the ASAP7 spine pipeline (`mbo asap7`) on BioHPC.
      Pick the units (movies with enough frames) and set the channel, first frame, MAD threshold and detrend window.

   **Send** copies each source with `<name>.lab4.json` beside it. With processing on, it then checks each `.mesc`
   landed whole and submits one SLURM job per unit. Results go to `masknmf_asap7/<unit>_detrend_<time>/` beside the
   `.mesc`. **Check** gets job states from `sacct`.
4. **Browse storage.** List BioHPC folders and see which items have metadata. Select one to attach metadata.
   **Scan** catalogs a folder and everything under it. Double-click a folder to enter it, or a dataset to open it.
   Select an `.h5` (from `lab4.convert`) to **Register in Lab4**; new experiment groups, subjects and sessions are
   added in the same transaction. A database icon marks files that are a Lab4 recording's data; **Show in Lab4**
   opens one. **Load into the form** fills the metadata form from the selected item's metadata.
5. **Lab4 recordings.** Every recording in Lab4, filterable. Pick one to edit its label, weight and data path, its
   session's notes, and its subject's columns, or add an injection (where the server has the Injection table). **Save to Lab4** lists the changes and asks first.
   The key (experimenter, group, subject, session start, device) cannot change here: other rows point at it, and lab
   members cannot delete. With a metadata file beside the data, Save can rewrite it with the saved values, keeping its
   extra fields. **Refresh** keeps unsaved edits and takes what others changed elsewhere. Double-click a recording,
   or **Show in Browse**, to list its folder; **Use in the metadata form** copies it to Transfer's and Browse's form.
6. **Results.** One row per recording and unit, with its frame rate, frames, indicator, the masknmf and vnoiser
   runs on it and their figures and tables, from every machine. Pick a row to open its data in `mbo`, a run in
   `masknmf view` or its log, or double-click a result file. **Scan machines** catalogs every machine's folders;
   `lab4-scan [machine ...]` does the same headless, e.g. from a timer. Units come from `.mesc` headers (read only
   where the file opens in place) and `<recording>__MSession_N_MUnit_N.tif` exports; runs and results are matched
   to them by the recording and unit names in their paths and inputs. A machine that doesn't answer keeps its last
   scan.
7. **Processes.** CPU, memory and each NVIDIA GPU's memory, use and temperature, every 2 s, and which GPU mbo's
   viewer renders with and which suite2p and cellpose compute on (`mbo gpu --json`). **Programs** lists the viewers
   the Studio opened and mbo's background tasks (suite2p, Save As) with their CPU, memory, GPU memory and progress;
   each has its log and a stop button (mbo's tasks stop through `mbo processes --kill`). **Other GPU users** lists
   every other process holding GPU memory.
8. **Human slices** (beta, off until turned on in Settings > Pages). Track human slices, with demo rows seeded from Shobhana's files in `/biohpc/data4/Shobhana`.
   A slice's `file_match` finds its files: every word must be in the path, a `YYYY-MM-DD` word matches any spelling
   of that date (`7-27-2026`, `260727`, `May21st_2026`), and `-word` excludes. Filter the tables with words,
   `column:value`, or `column=value` for an exact match. Cells edit as in Excel: double-click one, or click it and
   type or press F2; Enter, Tab and the arrows move on, Escape cancels, Delete empties a cell, and Ctrl+Delete
   deletes the picked rows. Double-click a file to open it; over
   ssh it is first copied to `~/.imgui_lab4_interface/cache`, after asking. Rows belong to whoever added them;
   `shobhana` is the admin. *acting as* picks the user. *Read images and ephys* reads the `.mesc` files the slices
   match and each MIES `.nwb` (copied to the cache first over ssh, after asking); a picked slice then shows its scope
   images, double-click one to open that unit in mbo, and the current-clamp runs recorded on its day, with resting
   Vm, input resistance and spike count.

Opening a dataset needs the share mounted (ssh can only list) and the viewers set in Settings.

| kind | opens with |
|------|------------|
| `tiff`, `tiff-series`, `zarr`, `mesc`, `hdf5`, `suite2p-plane`, `suite2p-run` | `mbo <path>` |
| `voltage-pf` | `mbo curate <path>` |
| `masknmf-results`, `masknmf-run`, `roicat-tracking` | `masknmf view <path>` |

## On the Lab4 website

Runs the window for everyone signed in to Lab4, on a machine with `/biohpc` mounted. The environment needs
`pml_utilities[server]`.

```bash
python -m imgui_lab4_interface.hosted serve --lab4 http://<lab4 address> --host <address the lab4 server can reach>
```

On lab-research it is a service, `deploy/lab4-studio.service`: its own account, half the cores, and nothing writable
but `/biohpc` and its state. Pipeline runs keep going when it restarts.

```bash
sudo install -d -o "$USER" /opt/lab4-studio /opt/lab4-studio-python
# the service cannot read home folders, where uv keeps its Pythons otherwise
export UV_PYTHON_INSTALL_DIR=/opt/lab4-studio-python UV_PYTHON_PREFERENCE=only-managed
curl -fsSL https://gitlab.com/losonczylab/pml_envs/-/raw/main/scripts/install.sh | PML_ENV_NAME=/opt/lab4-studio PML_EXTRAS=none PML_OPEN=0 bash
source /opt/lab4-studio/.venv/bin/activate
# the installer's locked versions can be older than the website needs
uv pip install "imgui_lab4_interface @ git+https://github.com/FlynnOConnell/imgui_lab4_interface@main" \
    "pml_utilities[server] @ git+https://github.com/FlynnOConnell/pml_utilities@main"
sudo deploy/install_service.sh http://server.memorylongevity.org <address the lab4 server can reach>
sudo systemctl enable --now lab4-studio
journalctl -u lab4-studio -f
```

Select a file in Browse storage to open it in a tab: the Studio viewer (or double-click), the dashboard for a `.mesc`,
the stack annotator for a Z-stack. A hidden tab keeps its program and draws nothing. masknmf and voltage results open
only on the desktop. The dashboard and the annotator need pml_utilities newer than 4.1.1.

Viewers read all of `/biohpc` and save only in the user's Lab4 folders; the kernel enforces this, so the machine needs
Linux 5.13 or later.

ROIs, figures and pipeline runs are saved in the user's staging folder, `staging/` in their default folder until they
pick another under Profile & credentials on the website. The Staging page lists each recording with work in it.

| button | effect |
|--------|--------|
| Keep | copies new and changed files to `<recording>_processed` beside the recording, or to the default folder when the recording is not in one of the user's folders |
| Delete | deletes the staged copy; kept files stay |

Viewers read staging first, then `<recording>_processed`. Deleting the staged copy of someone else's recording therefore
hides its kept work from viewers. ROIs are saved as they are drawn unless the user turns autosave off.

| option | default | limits |
|--------|---------|--------|
| `--max-viewers` | 4 | viewers one person has open |
| `--max-sessions` | 20 | windows and viewers of everyone together |
| `--idle-minutes` | 30 | time a program runs with no page open |

## Files on disk

Under `~/.imgui_lab4_interface/` (or `IMGUI_LAB4_HOME`):

| file | holds |
|------|-------|
| `settings.json` | settings |
| `recent.json` | recent sources, shown in the rail |
| `window.ini` | window layout |
| `catalog.sqlite` | the catalog: `datasets`, `folders`, `metadata`, `units`, `runs`, `results`, `scans` |
| `slices.sqlite` | the slice tables: `patients`, `slices`, `assays`, the `files` index, and the `images` and `runs` read from raw data |
| `cache/` | files copied from BioHPC to open |
| `logs/` | viewer output |
| `launched.json` | programs the Studio started, for Processes |
| `opened.json` | paths opened from Open data |
| `jobs.json` | submitted processing jobs |
| `staged.json` | on the website: each folder in staging and its recording |

## Development database

Never develop against the Lab4 server. `scripts/dev_db.py` runs a local Lab4 database on `127.0.0.1:55433`
(PostgreSQL 16 through [pixi](https://pixi.sh)), built from a Lab4 checkout (`~/repos/lab4`, or `--lab4`).

```bash
.venv/Scripts/python scripts/dev_db.py up      # create on first run, then start; down stops, reset rebuilds
LAB4_SECRETS_PATH=.dev/secrets.json lab4
```

## Tests

```bash
uv run pytest
```

Tests point `LAB4_SECRETS_PATH` at a missing file. `tests/test_database.py` needs the development database and
skips without it.

## Actions that change files

Nothing is deleted, moved or renamed on BioHPC. Every action that writes data or deletes rows asks first:

| action | writes | asks with |
|--------|--------|-----------|
| Transfer: Send | the sources and their metadata files, then any processing jobs; with overwrite on, replaces what is there | Send to BioHPC? |
| Browse: Attach metadata | `<name>.lab4.json` | Attach metadata? |
| Lab4 recordings: Save to Lab4 | the recording's, session's and subject's columns outside the key, then, if ticked, the metadata file beside its data | Save to Lab4? |
| Lab4 recordings: Add injection | an Injection row | Add to Lab4? |
| Human slices: open a file over ssh | a copy in `cache/` | Copy to this machine? |
| Human slices: Read images and ephys over ssh | copies in `cache/` | Copy to this machine? |
| Human slices: Export | a csv | the system save dialog |
| Human slices: Delete, Reset rows | rows in `slices.sqlite` | Delete rows?, Reset rows? |

Editing a cell saves it on Enter. The app's own files (`settings.json`, `recent.json`, `window.ini`,
`catalog.sqlite`, `logs/`, `jobs.json`) are written without asking. A `slices.sqlite` from an older version is kept
as `slices.v<N>.sqlite`.
