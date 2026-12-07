# Smart 3D Character Swing Sync — Current State & Next Steps

Status as of 2026-12-07 (FE kitchen-sink depth/world V5 — arms).  
Scope: post-analysis **Smart 3D → Compare / Overlay** Three.js GLB figures, and how they should eventually reuse the same contact-timing work we already built for Magic Shot / Fun Control / Ideal Form.

### V4–V5 kitchen-sink (no SAM / no HF)

Throw-everything-at-depth for foreshortening (sit-vs-crouch legs, flat arms):

| Layer | What landed |
| --- | --- |
| Hybrid fuse | Image lateral silhouette + **world-dominated forward depth** on **legs** (`≈0.88`) and **arms** (shoulders `≈0.72`, elbow/wrist `≈0.85`). Lateral always from image — never L/R rename |
| Depth prior | Analyzer emits `depth_prior` (fused image-z + world-z); FE synthesizes the same on older clips |
| Anatomy | Bone-length restore: thigh/shin (knees **back**) + upper-arm/forearm (reach keep-dir + world hint); thigh pitch clamp; min hip height |
| Temporal | Stick EMA + extra Z lag on hips/knees/ankles |
| Modal parity | `POSE_MODEL_COMPLEXITY=2` on **user + train** (re-index library after deploy) |
| Ideal Form | Prefer same stroke / lob neighbour before falling back to top-1 Drive |

SAM-3D Body intentionally out of scope until Hugging Face is enabled.

---

## 1. What exists today (confirmed)

### UI surface

After technique analysis, **Smart 3D** has four layers:

| Layer | What you see | Motion source |
| --- | --- | --- |
| Player / Ideal Form | Orbit / hologram video + MediaPipe dots | Video scrub (not GLB) |
| **Compare** | Ideal (silver) left, player right — side-by-side GLBs | Shared Play clock |
| **Overlay** | Both stacked (player ghosted) | Same Play clock |

Key files:

- `app/src/screens/techniqueResults/Smart3DView.tsx` — host, layers, wires tracks into models
- `app/src/screens/techniqueResults/Smart3DModels.tsx` — R3F/Three canvas, Play / rotate, GLB load
- `app/src/screens/techniqueResults/smart3dMotion.ts` — motion tracks (`yaw` / `tilt` / `drop` only)
- Assets: `app/assets/smart3d/models/{ideal,player}-{male,female}.glb`

Gender comes from profile (`figureGender`): Female → female GLBs; everything else → male.

### Play / rotate behaviour

- Drag sideways or arrow buttons rotate **both** figures together.
- **Play** runs a shared 0→1 clock over a fixed **`PLAY_SECONDS = 2.6`**.
- Each figure samples its `MotionTrack` and applies **whole-body** `rotation` + vertical `drop`.
- There is **no scrubber**, no sync to the source video timeline, no slow-mo.

### Critical constraint: GLBs are static meshes

The shipped GLBs are single-node / single-mesh Tripo-style assets:

- **0 skins, 0 animations, no joint hierarchy**
- Comment in `smart3dMotion.ts`: *“The GLB figures have no skeleton, so the swing is carried by turning, leaning and dropping the whole body.”*

So “Play showing the swing pattern” today means a **rigid torso turn / lean / sink**, not arms, legs, or racket following MediaPipe/YOLO.

---

## 2. User motion (MediaPipe + YOLO) — partially wired

### Pipeline into Smart 3D

```
Upload + contactMs/contactFrame
  → POST /technique/analyze
  → Modal (modal_app.py): MediaPipe Pose + YOLOv8n every frame
  → resolveImpactFrameIndex → metrics.impact_frame_resolved
  → GET /technique/analysis/:id/pose-overlay  (dense frames)
  → technique.tsx → Smart3DView(poseFrames, impactFrame, fps)
  → playerMotionTrack(...)
```

- **MediaPipe**: full-body landmarks (image-space `x,y,z,visibility`), player cropped via YOLO person box.
- **YOLO**: ball (COCO 32) + racket (COCO 38) → contact candidates; also racket/ball boxes merged onto pose rows.
- **Impact priority** (`server/src/technique/resolveImpactFrame.ts`):
  1. User-marked frame / ms  
  2. YOLO ball∩racket run nearest wrist-speed peak  
  3. Global YOLO median / clip center / clip end  

### What `playerMotionTrack` actually uses

Window: **0.9s before → 0.5s after** contact, resampled to 60 samples.

Uses **only** shoulders + hips:

- `yaw` — shoulder/hip line turn (depth if available, else foreshortening)
- `tilt` — torso lean
- `drop` — hip drop vs peak

If fewer than 6 usable torso frames → track is `null` → figure stays at REST (static).

**Confirmed:** the player figure *is* driven by real user MediaPipe, but only as a coarse whole-body motion. **No arm / racket / leg articulation yet.**

---

## 3. Ideal / pro motion — not data-driven yet

### What Compare’s silver figure does today

`idealMotionTrack(side, contactAt)` is **hand-keyed**:

- Yaw keyframes ≈ `0 → -45° → +10° → +55°` (smoothstep)
- Same for tilt/drop
- Only sync trick: it takes the **player’s `contactAt`** so both figures “hit” on the same beat of the shared 2.6s clock

It does **not** read:

- matched `train_sample.poseSequence` (Neon pro library)
- `pro_reference.pose`
- Ideal Form `contacts.json` / hologram keypoints
- shot type / camera view beyond handedness sign

### What Neon already has (unused by GLBs)

| Store | Useful fields | Used by |
| --- | --- | --- |
| `train_sample` | `poseSequence`, `extractionMeta.impact_frame_resolved` | k-NN retrieval, `/joints` (contact angles only), body-mobility |
| `pro_reference` | per-frame image + **world** landmarks, fps | Magic Shot pose-correction path |
| `pro_hologram_render` | contactFrame, keypoints, orbitVideo | Ideal Form Player/Pro video layers |
| Disk / volume `contacts.json` via `proShotLibrary.ts` | `{stroke}:{view} → contact frame` | Ideal Form stills / orbits |

**Confirmed gap:** there is **no FE endpoint that returns a full pro pose sequence + impact** for Smart 3D Compare/Overlay. Neon has the data; the GLB path never consumes it.

---

## 4. The hard part we already solved: hit timing alignment

This is the Magic Shot / Comfy / Ideal Form “curve” work — the same problem Smart 3D characters must inherit.

### A. Contact as the anchor

Everything good in this codebase lines swings up on **contact**, not on clip start:

- User: `impact_frame_resolved` (user mark > YOLO+wrist peak > fallbacks)
- Pro train clips: median ball∩racket, else last frame (clips trimmed to end at contact)
- Ideal Form library: explicit `contacts.json` per `{preset}:{view}` — **never guessed** when missing

### B. Fun Control / Comfy correction video (`openPoseVideo.ts` + `proTimeAlign.ts`)

1. Sample a **~2s window** of frames centered on user contact (`sampleImpactWindowFrameIndices`).
2. Map each user frame → pro frame with **contact-to-contact**:
   - `proImpact + (f - userImpact) / userFps * proFps`
   - Lerp between pro pose rows (`impactAlignedProPoseAt`).
3. **Trust ramp** at pro clip edges (`proTrustByImpact`) so we don’t invent poses off the ends.
4. **Blend envelope** (`blendEnvelope`): full weight through contact + ~250ms, then cosine ease out; soft floors so the racket arm never fully drops to the athlete’s own (incorrect) pose mid-hit.
5. Clean → retarget → blend arms by angle → restore limb lengths → light smoothing, with **`racketArmPeakKeeper`** so contact isn’t smoothed into a stiff short swing.
6. Ball overlay: `cleanBallTrack` + `meetBallAtContact` so the ball meets the racket head at the hit frame.

### C. Pose-correction engine (`poseCorrection/engine/stroke.ts`) — best template for 3D

- `detectStroke`: racket side = faster wrist; contact = peak speed (or override); start/end = speed &lt; 10% of peak.
- **`warpTime`**: piecewise-linear time warp  
  - player `[start→contact]` ↔ ref `[start→contact]`  
  - player `[contact→end]` ↔ ref `[contact→end]`  
  This handles **different swing speeds**, not just a contact offset.
- `alignReference`: sample the pro track at the warped time for every player frame.

### D. Kinetic chain hints (app)

`app/src/lib/kineticChain.ts` — ideal peak offsets relative to contact (legs → hips → torso → arm → racket). Useful as phase markers for character animation, not as the motion source itself.

### E. Ideal Form orbit caveat

Hologram orbit keypoints are **spatial scrub** along the Seedance orbit clip — **not** swing-time aligned. Do not drive character swing sync from orbit frames.

---

## 5. Confirmed answer to “do we have the hitting motion yet?”

**No — not in the sense you mean.**

| Expectation | Reality today |
| --- | --- |
| Play shows user’s MediaPipe/YOLO swing on the character | Only whole-body yaw/tilt/drop from shoulders/hips |
| Silver figure shows pro library MediaPipe/YOLO swing | Procedural fake keyframes; Neon unused |
| User and pro hit on the true contact frames, warped | Shared clock + shared `contactAt` fraction only; no `warpTime` |
| Arms / racket / legs follow landmarks | Impossible on current GLBs (no skeleton) |
| Ball-hit timing parity with Magic Shot | Logic exists server-side; not connected to Smart 3D GLBs |

Compare/Overlay with GLBs is a **visual shell + coarse torso demo**. The real timing/smoothing stack already lives in Fun Control + pose-correction and is the playbook for next steps.

---

## 6. Next steps — get characters to hit at the right time

Ordered for dependency, not wish-list length.

### Step 0 — Get jointed characters (blocker)

Current Tripo GLBs are **static single meshes** (1 node, 0 skins, 0 animations). MediaPipe gives us ~33 landmarks (shoulders, elbows, wrists, hips, knees, ankles, …). Those landmarks can only drive a figure that has **bones** those joints map onto.

#### Recommended path: skinned GLB + MediaPipe → bone retarget

1. **Replace the four assets** with skinned characters that keep the same look language (player color + silver ideal, male/female):
   - Export from Blender / Mixamo / Ready Player Me / VRM as GLB with a standard humanoid skeleton (`Hips`, `Spine`, `LeftArm`, `LeftForeArm`, `LeftHand`, `LeftUpLeg`, `LeftLeg`, `LeftFoot`, …).
   - Must include `skin` + `joints` in the GLB (verify with a glTF inspector: skins ≥ 1, joints ≫ 0).
   - Keep a racket as a child of the racket-hand bone (or a separate mesh parented in code).

2. **Load in Three.js the same way** (`GLTFLoader` already in `Smart3DModels.tsx`), but instead of rotating the root group only:
   - Find `gltf.scene` → `SkinnedMesh` + `skeleton.bones`
   - Build a **name map**: MediaPipe landmark pairs → bone names  
     e.g. `LEFT_SHOULDER→LEFT_ELBOW` drives `LeftArm`, `LEFT_ELBOW→LEFT_WRIST` drives `LeftForeArm`, hips→knees→ankles for legs, mid-hip for root, etc.

3. **Drive bones from MediaPipe world landmarks** (preferred) each Play frame:
   - For each bone: set rotation so its local +Y (or bind axis) aims along the landmark segment direction.
   - This is the same idea as `poseCorrection/engine/correct.ts` (bone-direction / spherical blend) and Fun Control’s `blendArmsByAngle` / `restoreLimbLengths` — just applied to a 3D skeleton instead of a 2D SVG/control clip.
   - Root (`Hips`): position + yaw from hip midpoint / shoulder line (what today’s `yaw/tilt/drop` already approximates).
   - Hands/racket: optional YOLO racket box → slight extra wrist/racket orientation.

4. **Ship world landmarks** from analyze (pose-correction already requires them). Image-only `x,y` is too weak for clean 3D elbows/knees; depth-from-foreshortening will look broken on side views.

#### Faster interim (prove timing before art)

- Build a **procedural stick / capsule puppet** in Three.js (cylinders between MP joints). Same retarget math, no new art.
- Or keep the static GLB as a non-moving “mannequin” and draw the **existing pose skeleton overlay** in 3D for Play — useful for sync QA only, not the product look.

#### What will *not* work

- “Rigging” the current Tripo meshes in-app — there is no joint hierarchy to bind.
- Vertex morph / whole-mesh bend — won’t give independent elbows/knees.
- Reusing Ideal Form orbit keypoints as bone angles — those are spatial orbit scrub, not swing joints.

#### Art checklist for new GLBs

- [ ] Bind pose roughly T- or A-pose, feet on ground, facing +Z (document the facing; code assumes one)
- [ ] Same approximate proportions male/female so Overlay stack lines up (`FIGURE_H` scale stays)
- [ ] Silver ideal = same rig, different materials (shared retarget code)
- [ ] Bone names stable across all four files (one map in code)
- [ ] Racket either skinned to hand or a separate empty on the hand bone
- [ ] File size sane for mobile (current statics are ~1–2 MB each; skinned will be larger — watch Android memory)

Until a skinned (or procedural) rig lands, “pulling YOLO/MediaPipe into the character” stops at torso turn.

### Step 0b — Status (2026-11-30)

- Designer v13 **CLEAN** GLB is in the app (`player-rigged-v13.glb`): 22 joints, skinned, no clip animations. Rest pose is **A-pose** (arms mostly ±X, legs −Y).
- **Bone hinges disabled on device** after euler retarget melted “Your Shot” (limbs collapsed). Play uses **root torso** yaw/tilt/drop only until proper parent-space FK lands.
- **Ideal Form GLB now loads Neon pro MediaPipe**: `GET /technique/analysis/:id/smart3d-ideal-pose` returns the top retrieval neighbour’s `train_sample.poseSequence` + `impact_frame_resolved`. FE builds Ideal’s torso track from that (same `playerMotionTrack` pipeline). Example for analysis `8f3e3b19…`: neighbour `54c3fb3e…` Backhand Drive · Advanced, 63 frames, impact 30.
- Full articulated Ideal/player swings (knees, twist, racket arm) still need real bone FK from those sequences — data is in Neon; retarget is the gap.
- Both Ideal + player share the male CLEAN mesh (silver tint on Ideal) until dedicated silver/female assets arrive.

### Step 1 — Serve timed pose sequences to the FE

Add something like:

`GET /technique/analysis/:id/smart3d-motion`

Return for **user** and **matched pro** (or Ideal Form neighbour):

- `fps`, `impactFrame`, `racketSide`
- dense pose frames (prefer **world** landmarks if available; otherwise image + scale metadata)
- optional YOLO ball/racket series for the same window
- stroke window `{ startFrame, contactFrame, endFrame }` (reuse `detectStroke` semantics)

Reuse:

- User: existing pose-overlay density + `impact_frame_resolved`
- Pro: `getTrainSamplePoseSequence` + `getTrainSampleImpactMeta`, or `pro_reference` when on the Magic Shot path
- Ideal Form contacts: `readProContactFrame` when the neighbour is a library clip

### Step 2 — Contact-anchored time warp on the client (or server)

Do **not** stretch both swings onto a fixed 2.6s with a synthetic ideal curve.

Reuse `warpTime` / `alignReference` ideas:

1. Detect (or load) user stroke window + pro stroke window.
2. Build a shared playback clock in **player time** (or normalized phase with contact at a fixed fraction).
3. At each clock `t`, sample **user** pose at player time and **ideal** pose at `warpTime(t, …)`.
4. Keep Magic Shot envelopes in mind if you blend / ghost: full fidelity through contact, ease out after.

Also:

- Stop assuming `proFps === userFps` without reading stored fps / `totalFrames`.
- Keep user-marked contact as the highest-priority anchor (same as analyze).

### Step 3 — Retarget landmarks → character

Once a rig exists:

- Map MediaPipe 33 → bone rotations (bone-direction / spherical blend from `poseCorrection/engine/correct.ts` is the closest prior art).
- Resolve handedness the same way as Fun Control (`racketSide`, YOLO racket votes) — MediaPipe L/R alone is unreliable.
- Preserve racket-arm peak around contact (`racketArmPeakKeeper` lesson): do not over-smooth the hit.
- Optional: kinetic-chain phase markers to emphasize lag (legs→hips→torso→arm→racket).

### Step 4 — Align “hit the ball” visually

Parity with Magic Shot polish:

- Contact frame from user mark / YOLO∩wrist peak must be the **same frame index** the 3D clock treats as contact.
- If showing a ball in 3D later: port `cleanBallTrack` + `meetBallAtContact` so the ball meets the racket at that frame.
- Compare mode: both characters reach contact pose on the **same clock beat** via warp, not via inventing an ideal curve.
- Overlay mode: same warp; ghost opacity can stay; avoid double-drawing orbit scrub as if it were swing time.

### Step 5 — Playback UX

- Scrubber tied to real swing window (before/after contact), not only Play once.
- Optional link: scrubbing Smart 3D also seeks the analysis video / Ideal Form still at the warped frame.
- Show when tracks are missing (today REST is silent).

### Step 6 — Validation checklist

- [ ] User-marked contact → both figures contact pose on that beat  
- [ ] YOLO-only contact (no user mark) → same  
- [ ] Fast vs slow swings still meet at contact (`warpTime` cases in `engine.test.ts`)  
- [ ] Lefty / righty + male / female GLBs  
- [ ] Forehand / backhand / volley / serve neighbour from Neon  
- [ ] Missing pro sequence → clear fallback (don’t silently play fake ideal curve)  
- [ ] Android GLB path still stable (recent Compare crash / GLB load fixes)  

---

## 7. Code map (quick reference)

| Concern | Primary files |
| --- | --- |
| GLB Compare/Overlay UI | `Smart3DView.tsx`, `Smart3DModels.tsx` |
| Current motion (torso only) | `smart3dMotion.ts` |
| User impact resolution | `resolveImpactFrame.ts`, `impactPoseContext.ts` |
| Dense user poses to FE | pose-overlay route + `technique.tsx` |
| Pro library contacts / stills | `proShotLibrary.ts`, `contacts.json` |
| Pro Neon sequences | `trainRetrieval.ts`, `train_sample` |
| Contact-to-contact map (Fun Control) | `proTimeAlign.ts`, `openPoseVideo.ts` |
| Best time-warp template | `poseCorrection/engine/stroke.ts` (`warpTime`, `detectStroke`) |
| Kinetic phase offsets | `app/src/lib/kineticChain.ts` |

---

## 8. Bottom line

- Compare/Overlay **look** is in: male/female player + silver ideal GLBs, rotate, Play.
- Player Play is a **coarse MediaPipe torso** motion around the real impact frame.
- Ideal Play is **fake**; Neon pro MediaPipe/YOLO is **not** on the wire to these figures.
- The **hard timing/smoothing work already exists** in Magic Shot / Fun Control / pose-correction (`warpTime`, contact anchors, blend envelopes, peak-preserving smooth). Next work is: **rigged characters + serve pro sequences + reuse that warp**, so both characters actually swing and meet the ball on the same beat.
