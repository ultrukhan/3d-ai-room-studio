# 3D AI Room Studio

Interactive single-photo RGB-D room reconstruction and 3D furniture replacement studio built with **Three.js** and promptable visual perception.

**Live Interactive Demo:** [https://ultrukhan.github.io/3d-ai-room-studio/](https://ultrukhan.github.io/3d-ai-room-studio/)

---

## Overview & Key Features

- **Single-Photo 2.5D/3D Reconstruction:** Decodes 7-edge piecewise-linear RGB metric depth maps (Nano Banana 3 format) and grayscale depth maps (`Depth Pro` / `MoGe`) with nearest-neighbor sampling and discontinuity edge cutting.
- **Static 2.5D Photo Mode (`±3°`):** Constrains viewpoint orbit around the original capture perspective while rendering an unwarped `Clean 2D Backdrop` behind the occlusion mesh so single-view holes never appear.
- **Normal-Map Horizon Alignment:** Decodes camera-space 3D surface normals (with deterministic RANSAC plane-fit fallback) to compute the shortest-arc leveling quaternion and keep inserted furniture grounded level to the floor.
- **Dual-Depth Auto-Localization:** Compares pre-removal and clean-plate depth maps to automatically localize the erased object footprint in 3D space.
- **One-Click Office Example & Synthetic Demo:** Loads a calibrated real-world office example (`demo_office/`) automatically when served over HTTP(S), alongside an analytical bedroom demo and drag-and-drop `.glb` / `.gltf` asset support.
- **Real-Time Lighting & Export:** Adjustable directional light azimuth/elevation, planar floor `ShadowMaterial`, gizmo controls (`Move`, `Rotate`, `Scale`), click-to-place floor raycasting, and gizmo-free PNG export.

---

## Quick Start

### 1. Static HTML Tool (Browser Only)

Open the live deployment at **[https://ultrukhan.github.io/3d-ai-room-studio/](https://ultrukhan.github.io/3d-ai-room-studio/)** or serve the repository directory with any static HTTP server:

```bash
python -m http.server 8000
```

Supports uploading Clean RGB, Depth Map, Original Depth, Normal Map, drag-and-drop `.glb`/`.gltf` files, direct `.glb` URLs, and the built-in **Office Example** / **Synthetic Demo** presets.

### 2. Full Local Stack (Optional Python Store-URL Resolver)

To automatically resolve product links from online stores (IKEA 3D catalog endpoints, JSON-LD `3DModel` schemas, or `<model-viewer>` tags) with local disk caching, run the included lightweight Python server (`server.py` uses Python's standard library + `requests`):

```bash
python server.py
```

Then open `http://localhost:8000` in your browser.

Optional environment variables for 2D product-page fallback synthesis (`server.py`):

- `FAL_KEY` — fal.ai TRELLIS image-to-3D generation
- `TRIPO_API_KEY` — Tripo3D image-to-3D generation

---

## Controls & Keyboard Shortcuts

| Input / Shortcut | Action |
| --- | --- |
| `LMB` / `RMB` / `Scroll` | Orbit (bounded to `±3°` in Static Photo Mode), pan, and zoom |
| `W` / `E` / `R` | Switch transform gizmo mode (`Move` / `Rotate` / `Scale`) |
| `Click Scene to Place` | Raycast click onto reconstructed floor/surfaces (`Esc` cancels) |
| `Photo View` | Snap camera back to the original capture optical axis |
| `Export PNG` | Export clean gizmo-free PNG render |

---

## Repository Structure

```text
3d-ai-room-studio/
├── index.html          Zero-build Three.js interactive studio frontend
├── server.py           Optional local Python CORS proxy & URL-to-3D resolver
├── demo_office/        Pre-loaded office example RGB, depth, normal maps & GLB
├── .nojekyll           Direct static asset serving on GitHub Pages
├── .gitignore
└── README.md
```
