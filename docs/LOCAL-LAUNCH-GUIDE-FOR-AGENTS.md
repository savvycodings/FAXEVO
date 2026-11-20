# Xevo local launch guide (for Cursor agents)

Hand this file to another Cursor agent working in a **copy of this monorepo** (same layout, different folder/remote). It explains how the stack boots, what runs where, and the minimum path to get the app usable.

**Do not commit secrets.** Copy env templates and fill values from a teammate or password manager. Never paste real API keys into chat or docs.

---

## 1. What this monorepo is

Three git remotes / folders:

| Role | Folder | Typical remote | What it is |
|------|--------|----------------|------------|
| **FA** (umbrella) | repo root | FAXEVO | Docs, Modal scripts, `Workflows/` (ngrok, model download), shared ops |
| **FE** (frontend) | `app/` | FEXEVO | Expo / React Native app (also web via Expo) |
| **BE** (backend) | `server/` | BEXEVO | Express API (TypeScript → `dist/`) |

`app/` and `server/` each have their **own** `.git`. Day-to-day FE/BE commits happen inside those folders. The root FA repo holds docs/workflows; it does **not** need to contain FE/BE history.

### Mental model

```
Phone / browser (Expo)
        │  HTTPS or HTTP
        ▼
Backend API  (:3050 locally, or ngrok / Railway)
        │
        ├─► Neon Postgres (DATABASE_URL)
        ├─► Cloud APIs (OpenAI, Gemini, fal, Cloudinary, Resend, …)
        └─► Optional GPU box (often ANOTHER PC)
                ├─ ComfyUI      :8188  (correction video / images)
                ├─ Unsloth LLM  :8888  (local coach text)
                └─ Chatterbox   :8889 / :8890  (TTS EN / ES)
```

**Important:** The API process (`server`) usually runs on the **same machine** as the Expo app during local work. Heavy AI (Comfy / Unsloth / TTS) often runs on a **dedicated GPU PC** (e.g. Kyle’s box) and is reached over **ngrok hostnames**, not `localhost`. The mobile app never talks to Comfy directly — only the API does.

---

## 2. Prerequisites to install

On the machine that will run FE + BE:

| Tool | Why |
|------|-----|
| **Node.js** (LTS, 20+) | Runtime |
| **pnpm 9.15.0** | `packageManager` pinned in FE/BE (`corepack enable` then `corepack prepare pnpm@9.15.0 --activate`) |
| **Git** | Clone remotes |
| **Expo tooling** | Comes with FE deps; for device: Expo Go or a dev client build |
| **ffmpeg** | Technique video processing (server may use `ffmpeg-static` or `FFMPEG_PATH`) |
| **ngrok** (optional) | Expose local API / GPU services with stable hostnames |

On the **GPU machine** (if using local AI instead of cloud-only):

| Service | Default port | Notes |
|---------|--------------|-------|
| ComfyUI | `8188` | Correction workflows; large Wan / Qwen weights |
| Unsloth Studio | `8888` | Local LLM (`XEVO_LLM_BASE_URL`) |
| Chatterbox TTS | `8889` / `8890` | EN / ES voice (`XEVO_TTS_*`) |

Model / weight checklist: `Workflows/models-from-env.md`. Download helpers: `Workflows/download-models.ps1`.

---

## 3. Clone / folder layout expected by agents

```
<workspace>/                 ← FA root
  app/                       ← FE (own git)
  server/                    ← BE (own git)
  Workflows/                 ← ngrok configs, model scripts
  docs/                      ← this file lives here
```

If the new repo only has FE or only BE, still treat URLs and ports the same; copy env patterns from the missing side.

---

## 4. Environment files (no secrets in this doc)

### Backend — `server/.env`

Create from teammate copy or `server/.env.railway.example` (Railway-oriented template).

**Minimum to boot API + talk to DB:**

- `DATABASE_URL` — Neon (or local Postgres)
- `BETTER_AUTH_SECRET`
- `BETTER_AUTH_URL` — must match how clients reach the API  
  - Local only: `http://localhost:3050`  
  - Phone over internet / shared tunnel: `https://xevo-api-kyle.ngrok-free.dev` (or your tunnel)
- `PUBLIC_BASE_URL` / `PUBLIC_VIDEO_BASE_URL` — same public base as auth URL in most local setups

**Commonly required for real features:**

- `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` (depending on text / analysis path)
- `CLOUDINARY_*` — media
- `RESEND_API_KEY` / `RESEND_FROM` — email verification
- `FAL_API_KEY` — some generation paths
- `MODAL_WEBHOOK_URL` / `TRAIN_MODAL_WEBHOOK_URL` — Modal padel analyze / train jobs
- `COMFYUI_BASE_URL` — e.g. `https://xevo-comfy-kyle.ngrok.dev` when Comfy is on another PC
- `XEVO_LLM_BASE_URL` — e.g. `https://xevo-sloth-kyle.ngrok.app/v1`
- `XEVO_TTS_BASE_URL` / `XEVO_TTS_ES_BASE_URL` — Chatterbox tunnels
- YOLO flags: `YOLO_DETECTION_*` (see server README)

Port: `PORT` or default **`3050`** (`server/src/index.ts` listens on `0.0.0.0`).

### Frontend — `app/.env`

Typical local-dev shape (values are examples of **shape**, not secrets):

```env
EXPO_PUBLIC_ENV=DEVELOPMENT
EXPO_PUBLIC_BACKEND_URL=https://xevo-api-kyle.ngrok-free.dev
EXPO_PUBLIC_BETTER_AUTH_URL=https://xevo-api-kyle.ngrok-free.dev
```

- If API is only on this PC and you use web/simulator on the same machine:  
  `EXPO_PUBLIC_BACKEND_URL=http://localhost:3050`  
  (script shortcut: `pnpm run web:local` in `app/`)
- If a **physical phone** must hit an API on a PC: use the **ngrok API hostname**, not `localhost` (phone localhost ≠ PC).
- Production-style FE against Railway API:  
  `pnpm run web:prod` → `https://bexevo-production.up.railway.app`

Restart Expo after changing any `EXPO_PUBLIC_*` var (they are inlined at bundler start).

---

## 5. Database

1. Put a working `DATABASE_URL` in `server/.env`.
2. Schema sync for local/dev (when ORM is ahead of DB):

```powershell
cd server
pnpm exec drizzle-kit push
```

Or migrations: `pnpm run db:migrate` (see `server/README.md` for failure modes on older DBs).

Neon is the usual hosted DB. The API process does **not** embed Postgres; it must reach Neon over the network.

---

## 6. Start order (recommended)

### A. GPU / AI box (if needed — often another developer’s PC)

Someone with the GPU machine starts:

1. ComfyUI → `:8188`
2. Unsloth → `:8888`
3. Chatterbox → `:8889` / `:8890`
4. ngrok tunnels so the API can reach them

Windows ngrok example (from FA root; auth token in `%LOCALAPPDATA%\ngrok\ngrok.yml`):

```powershell
ngrok start --config "%LOCALAPPDATA%\ngrok\ngrok.yml" --config Workflows/ngrok\ngrok.local.v2.yml xevo-api unsloth comfy voice voice-es
```

Configured hostnames (Kyle-style, see `Workflows/ngrok/ngrok.local.v2.yml`):

| Tunnel | Local addr | Hostname |
|--------|------------|----------|
| `xevo-api` | `3050` | `xevo-api-kyle.ngrok-free.dev` |
| `unsloth` | `8888` | `xevo-sloth-kyle.ngrok.app` |
| `comfy` | `8188` | `xevo-comfy-kyle.ngrok.dev` |
| `voice` | `8889` | `xevo-voice-kyle.ngrok.app` |
| `voice-es` | `8890` | `xevo-voice-es-kyle.ngrok.app` |

**If you are not that GPU owner:** you still run API + Expo locally, but `COMFYUI_BASE_URL` / `XEVO_LLM_*` / `XEVO_TTS_*` in `server/.env` must point at **whoever’s tunnels are live**. If those tunnels are down, login/basic API may work; analysis / corrections / TTS may fail.

### B. Backend API (this machine)

```powershell
cd server
pnpm install
pnpm run dev
```

What `pnpm run dev` does:

1. One-shot `tsc` → writes `dist/`
2. Concurrently: `tsc --watch` + `nodemon` watching `dist/` → `node dist/index.js`

Health check: open `http://localhost:3050` (or hit a known route). Process binds **`0.0.0.0:3050`**.

Production-style:

```powershell
pnpm run build
pnpm start
```

Optional: tunnel only the API:

```powershell
pnpm run ngrok
# or full multi-tunnel from FA Workflows (above)
```

### C. Frontend (this machine)

```powershell
cd app
pnpm install
pnpm start
# or web:
pnpm run web
# or web forced to local API:
pnpm run web:local
```

- Metro / Expo defaults: often **8081** (dev server).
- `web:local` uses port **8090** and `EXPO_PUBLIC_BACKEND_URL=http://localhost:3050`.
- Scan QR with Expo Go / dev client, or press `w` for web.

Ensure `app/.env` `EXPO_PUBLIC_BACKEND_URL` matches the API you actually started (localhost vs ngrok vs Railway).

---

## 7. “Is the server on another dev’s PC?”

| Piece | Typical location |
|-------|------------------|
| Expo Metro (FE) | Your laptop |
| Express API (`server` :3050) | Your laptop **or** Railway production |
| Neon DB | Cloud (not on anyone’s laptop) |
| Comfy / Unsloth / Chatterbox | Often a **shared GPU PC**, exposed via ngrok; API calls those URLs |
| Modal analyze/train | Cloud Modal endpoints in env |

So: **the “backend” the app calls is the Express API.** That API may then call services on another developer’s machine through ngrok. If you only start Expo and point at Railway (`bexevo-production.up.railway.app`), you are using the **hosted** API; GPU deps for that environment are whatever Railway’s env points at (often the same Kyle ngrok hostnames).

---

## 8. Two common launch profiles

### Profile 1 — Full local API (simplest for UI work)

1. `server/.env` → `BETTER_AUTH_URL` / public URLs = `http://localhost:3050`
2. `cd server && pnpm run dev`
3. `app/.env` → `EXPO_PUBLIC_BACKEND_URL=http://localhost:3050`
4. `cd app && pnpm run web:local` (or `pnpm start`)

Good for: auth UI, drills mock screens, most CRUD.  
Weak if: phone needs LAN/`localhost`, or you need live Comfy/LLM on another box without tunnels.

### Profile 2 — Local API + shared GPU via ngrok (matches current team `.env` shape)

1. GPU owner: Comfy / Unsloth / TTS + ngrok tunnels up
2. Your PC: `server/.env` `COMFYUI_BASE_URL`, `XEVO_LLM_*`, `XEVO_TTS_*` → those hostnames
3. Optional: also tunnel your API (`xevo-api-kyle…`) if phones/other people hit your API
4. `app/.env` → same public API base as `BETTER_AUTH_URL`
5. `pnpm run dev` in `server`, `pnpm start` in `app`

### Profile 3 — FE only against production API

1. No local `server` required
2. `cd app && pnpm run web:prod`  
   (or set `EXPO_PUBLIC_BACKEND_URL=https://bexevo-production.up.railway.app`)

---

## 9. Verification checklist

- [ ] `pnpm -v` shows 9.x  
- [ ] `server`: `pnpm run dev` stays up; no crash on missing `DATABASE_URL`  
- [ ] Browser/curl can reach API base URL  
- [ ] `app`: Expo starts; login or guest technique works if `ALLOW_GUEST_TECHNIQUE=true`  
- [ ] If analysis/corrections needed: Comfy/LLM URLs respond (ngrok browser warning pages count as “up” only if the API can POST through them)  
- [ ] After schema pulls: `drizzle-kit push` / migrate if SQL errors mention missing columns  

---

## 10. Commands cheat sheet

```powershell
# BE
cd server
pnpm install
pnpm run dev          # tsc + nodemon on :3050
pnpm run build && pnpm start
pnpm exec drizzle-kit push

# FE
cd app
pnpm install
pnpm start            # Expo
pnpm run web:local    # web → localhost:3050
pnpm run web:prod     # web → Railway API

# Tunnels (from FA root, Windows)
ngrok start --config "%LOCALAPPDATA%\ngrok\ngrok.yml" --config Workflows\ngrok\ngrok.local.v2.yml xevo-api unsloth comfy voice voice-es
```

---

## 11. Related docs

- `server/README.md` — BE scripts, Drizzle notes  
- `Workflows/models-from-env.md` — which local models env expects  
- `Workflows/ngrok/ngrok.local.v2.yml` — tunnel map  
- `server/.env.railway.example` — production-oriented variable list  
- `docs/SENIOR-DEV-HANDOFF-PACKAGE.md` — analysis / retrieval validation (not required to boot UI)  

---

## 12. Agent pitfalls

1. **Editing `EXPO_PUBLIC_*` without restarting Expo** → app still hits old API.  
2. **Phone + `localhost`** → wrong machine; use ngrok API URL or LAN IP carefully.  
3. **Starting only Expo** while `.env` points at a dead ngrok API → blank errors / auth failures.  
4. **Assuming Comfy runs on the same PC as Expo** → usually false; check `COMFYUI_BASE_URL`.  
5. **Committing `.env`** → forbidden; keep secrets out of the new repo.  
6. **FA root push vs FE/BE** → feature work in `app/` / `server/` remotes; FA is docs/ops.  
7. **`pnpm run dev` before `pnpm install`** in `server`/`app` → missing modules.  
8. **DB schema drift** → apply Drizzle push/migrate after pulling BE.

---

## 13. One-sentence summary for the next agent

Install Node + pnpm, put real `server/.env` + `app/.env` in place (especially `DATABASE_URL` and matching `EXPO_PUBLIC_BACKEND_URL` / `BETTER_AUTH_URL`), run `pnpm run dev` in `server` (port **3050**), run `pnpm start` or `web:local` in `app`, and treat Comfy/Unsloth/TTS as **optional remote GPU services** reached through ngrok from the API — not as something Expo starts itself.
