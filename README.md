# 🎥 **video-sync**  
*A Python tool to synchronize NSP data with camera recordings.*

## 📖 Documentation

For detailed documentation, please go to https://bcm-neurosurgery.github.io/video-sync/

## 📌 Introduction  
`video-sync` is a Python-based tool designed to synchronize **Neural Signal Processing (NSP) data** with camera recordings. It processes **NEV, NS5 files, and camera JSON files**, slices videos based on valid frames, and aligns audio with video. This ensures precise synchronization of neural and video data for analysis.

## 🛠️ Prerequisites  
Ensure you have the following installed before proceeding:  

- **[uv](https://docs.astral.sh/uv/getting-started/installation/)** (for Python and dependency management)  
- **FFmpeg** (for video and audio processing)

### Installing FFmpeg on Linux  

For **Ubuntu/Debian**:  
```sh
sudo apt update
sudo apt install ffmpeg
```

For **RHEL (with EPEL enabled)**:
```sh
sudo yum install epel-release
sudo yum install ffmpeg
```

## 📥 Installation
Clone the repository and set up the environment:
```sh
git clone git@github.com:BCM-Neurosurgery/video-sync.git
cd video-sync
```

Install the environment with uv:
```sh
uv sync --locked
```

`uv sync --locked` creates `.venv/` in the checkout, downloads a matching Python (3.12 or newer) if needed, and installs the exact versions in `uv.lock`. brpylib is installed from GitHub over SSH, so you need a GitHub SSH key set up.

## ⚙️ Configuration
Use one of the three canonical examples in [`configs/`](configs/):

| Workflow | Configuration |
| --- | --- |
| Raw NEV/NS5 pair defines the window | [`raw-neural-window.yaml`](configs/raw-neural-window.yaml) |
| Stitched NEV/NS5 pair defines the window | [`stitched-neural-window.yaml`](configs/stitched-neural-window.yaml) |
| Camera MP4 defines the window | [`video-window.yaml`](configs/video-window.yaml) |

For example:

```sh
cp configs/raw-neural-window.yaml config.yaml
```

Update the paths before running. See the [configuration guide](configs/README.md)
for job batching, directory discovery, and compatibility notes.

## 🚀 Usage
Run `stitch-videos` through uv with the path to the configuration:

```sh
uv run stitch-videos --config path/to/config.yaml
```

To run many configurations on Wrangell with Slurm, see [`scripts/sync.sbatch`](scripts/sync.sbatch).

## 📷 EMU Camera Serials

- 18486634 F1
- 23512908 F2
- 18486644 F3
- 18486638 B1
- 23512014 B2
- 23512906 R1
- 23512012 R2
- 23505577 R3

## 🏗️ Features

- ✔️ Synchronizes NEV and NS5 files with camera recordings
- ✔️ Slices video based on valid frames
- ✔️ Aligns audio with video for precise synchronization
- ✔️ Writes one task-level CSV mapping every camera's synced frames to source
  frames, Arduino chunk serials, NEV timestamps, and source NS5 sample indices
- ✔️ Supports configurable processing options

Each task's final outputs are flat and camera-explicit:

```text
<output_dir>/<task>/
├── <task>_<camera_serial>.mp4
└── <task>_frame_mapping.csv
```

Use `(camera_serial, synced_frame_idx)` to identify one row in the combined CSV.

## 📜 License

This project is licensed under the BSD-3-Clause License. See the LICENSE file for details.
