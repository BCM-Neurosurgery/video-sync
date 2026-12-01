# 📥 Installation

## Prerequisites
Before installing `video-sync`, ensure you have the following dependencies:

- **uv** (for Python and dependency management)
- **FFmpeg** (for video and audio processing)

### Installing uv

On **Linux** and **MacOS**:
```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On **Windows**:
```sh
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

See the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/) for other options.

### Installing FFmpeg
For **Ubuntu/Debian**:
```sh
sudo apt update
sudo apt install ffmpeg
```

For **RHEL (with EPEL enabled)**
```sh
sudo yum install epel-release
sudo yum install ffmpeg
```

For **MacOS**

Ensure [Homebrew](https://brew.sh/) is installed, then run:
```sh
brew install ffmpeg
```

For **Windows**

Use [Chocolatey](https://chocolatey.org/) (recommended):
```sh
choco install ffmpeg
```


## Installing video-sync

Clone the repository:

```sh
git clone git@github.com:BCM-Neurosurgery/video-sync.git
cd video-sync
```

Note: if you don't have permission, reach out to Yewen

For EMU tasks, check out branch `stitch-videos-to-neuro`
```sh
git checkout stitch-videos-to-neuro
```

For TRD tasks, checkout branch `trd`
```sh
git checkout trd
```

Install the environment with uv:

```sh
uv sync --locked
```

`uv sync --locked` creates `.venv/` in the checkout, downloads a matching Python (3.12 or newer) if needed, and installs the exact versions in `uv.lock`. brpylib is installed from GitHub over SSH, so you need a GitHub SSH key set up.
