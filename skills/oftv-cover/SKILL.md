---
name: oftv-cover
description: Make an OFTV video cover (1920x1080) by editing a real frame/photo of the model in Grok Imagine, falling back to Google Flow (Nano Banana) - DUCK's classic style, title behind the model. Triggers - "обкладинка", "обложка", "cover", "зроби обкладинку", "ковер для відео", "обкладинку для <модель>".
---

Talk to DUCK in Ukrainian; internal notes in English. Work without check-ins until there are 2 variants to show.

# oftv-cover - the cover route

## Hard rules (DUCK's)
- Always EDIT her real photo/frame. Never generate the model from scratch, never build the cover in code (rembg+PIL = "дешево").
- Style = the classic one: big cream serif title word BEHIND the model, a small handwritten line, warm cinematic color. Do not invent new styles without his "так".
- Title letters near her hide BEHIND her hair/shoulder (depth). Keep her face; if the AI changed it, overlay the real face back.
- English title. 1920x1080, 16:9. No children in frame.

## Steps
1. Pick the source: a sharp, frontal, well-lit frame (ffmpeg grab from the edit, or a photo from the raw folder). Copy it into the scratchpad - Chrome `file_upload` only takes files from the scratchpad.
2. Grok Imagine (grok.com/imagine, DUCK's Chrome via claude-in-chrome, already logged in): file_upload into the hidden file-input of the first card → editor opens. Prompt template:
   "Edit this exact photo, do NOT change her face. 16:9 YouTube-style cover. Huge cream serif word '<TITLE>' behind her; the letters closest to her are partially hidden BEHIND her hair and shoulder (depth layering: text sits between background and the woman). Small handwritten line '<subtitle>'. Warm cinematic grade."
   Each new prompt in the same post edits the current image. Download ONLY with the download button at the bottom of the right panel → `/Users/lest/Downloads/grok-image-<id>.jpg`.
3. Grok stuck, "Usage limit reached" or the face/letters are wrong → switch to Google Flow (Nano Banana) with the same frame and prompt, without asking. And the other way round.
4. Move results to the project's cover folder (`/Users/lest/U/01_OFTV/Моделі/<MODEL>/<YYYY-MM-DD_slug>/03_final/` or the edit folder), scale/crop to exactly 1920x1080 with ffmpeg.
5. Check yourself: face same as the model, title behind her, text readable at thumbnail size. Fix before showing.
6. Show DUCK 2 variants side by side (one image) with a recommendation; one question via buttons: which one.

Related memories: grok-imagine-howto, grok-flow-fallback, oftv-covers-grok-then-flow, cover-depth-layering, oftv-cover-classic-style.
