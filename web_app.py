import json
import shutil
import tempfile
from pathlib import Path
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
import uvicorn

from auth_manager import AuthManager
from bundler_core import (
    build_rag_chunks_json,
    bundle_selected_files,
    download_github_repo,
    is_ai_essential_file,
    is_github_url,
    scan_project_metrics,
)
from video_extractor import (
    build_video_chunks_json,
    extract_from_local_video,
    extract_from_video_url,
)

app = FastAPI(title="FileBundler Web")
auth_manager = AuthManager()

HTML_UI = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FileBundler — Chrome Web Studio</title>
  <style>
    * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }
    body { margin: 0; background: #F8FAFC; color: #0F172A; }
    header {
      background: #FFFFFF; border-bottom: 1px solid #CBD5E1;
      padding: 12px 20px; display: flex; flex-wrap: wrap;
      align-items: center; justify-content: space-between; gap: 10px;
    }
    .brand { font-size: 18px; font-weight: 800; color: #0F172A; }
    .tabs { display: flex; gap: 8px; }
    .tab-btn {
      padding: 8px 14px; border: 1px solid #CBD5E1; border-radius: 6px;
      background: #FFF; font-weight: 600; cursor: pointer;
    }
    .tab-btn.active { background: #F3E8FF; border: 2px solid #7C3AED; color: #6D28D9; }
    .container { max-width: 1180px; margin: 18px auto; padding: 0 14px; }
    .card {
      background: #FFF; border: 1px solid #CBD5E1; border-radius: 10px;
      padding: 16px; margin-bottom: 14px;
    }
    .row { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
    input[type="text"], select {
      flex: 1; min-width: 220px; padding: 9px 12px;
      border: 1px solid #CBD5E1; border-radius: 6px; font-size: 14px;
    }
    button.primary {
      background: #2563EB; color: #FFF; border: none;
      padding: 9px 16px; border-radius: 6px; font-weight: 600; cursor: pointer;
    }
    button.primary:hover { background: #1D4ED8; }
    button.chunk {
      background: #F3E8FF; color: #6D28D9; border: 1px solid #C084FC;
      padding: 9px 14px; border-radius: 6px; font-weight: 600; cursor: pointer;
    }
    button.secondary {
      background: #FFF; color: #0F172A; border: 1px solid #CBD5E1;
      padding: 9px 14px; border-radius: 6px; font-weight: 600; cursor: pointer;
    }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
    .pill {
      background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 6px;
      padding: 5px 10px; font-weight: 700; font-size: 12.5px;
    }
    textarea {
      width: 100%; height: 420px; font-family: Consolas, monospace;
      font-size: 12.5px; padding: 12px; border: 1px solid #CBD5E1;
      border-radius: 6px; resize: vertical;
    }
    .hidden { display: none; }
    .status { font-size: 13px; font-weight: 600; color: #475569; margin-bottom: 8px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">FileBundler <span style="font-size:12px;color:#2563EB;">Chrome Web</span></div>
    <div class="tabs">
      <button class="tab-btn active" id="tabFilesBtn" onclick="switchTab('files')">📁 Files, Repos & Docs</button>
      <button class="tab-btn" id="tabVideoBtn" onclick="switchTab('video')">🎬 Video & Insta Reel</button>
    </div>
  </header>

  <div class="container">
    <!-- FILES / GITHUB / DOCS TAB -->
    <div id="filesSection" class="card">
      <div class="row">
        <input type="text" id="sourceUrl" placeholder="Paste GitHub URL (https://github.com/user/repo) or local PC path..." />
        <select id="modeSelect" style="max-width: 190px;">
          <option value="ai">AI Required Data</option>
          <option value="all">All Data</option>
        </select>
        <button class="primary" id="btnRunSource" onclick="processSource()">Generate AI Data</button>
      </div>
      <div class="row">
        <input type="file" id="uploadFiles" multiple />
        <button class="secondary" onclick="uploadAndBundle()">Upload & Convert Files (PDF/Doc/Image/Code)</button>
      </div>
      <div class="status" id="filesStatus">Ready — Paste a GitHub URL or upload files.</div>
      <div class="pills">
        <div class="pill" id="pIncluded">Included: 0</div>
        <div class="pill" id="pChunks">Chunks: 0</div>
        <div class="pill" id="pWords">Words: 0</div>
        <div class="pill" id="pTokens">Tokens: 0</div>
      </div>
      <textarea id="filesOutput" readonly placeholder="AI-ready Markdown or RAG JSON chunks will appear here..."></textarea>
      <div class="row" style="margin-top:10px;">
        <button class="secondary" onclick="copyText('filesOutput')">Copy All</button>
        <button class="chunk" onclick="convertToChunks('files')">1. Convert to Chunks</button>
        <button class="secondary" id="btnDlFilesChunks" disabled onclick="downloadChunks('files')">2. Download Chunks (.json)</button>
        <button class="primary" onclick="downloadFile('filesOutput', 'filebundler_export.md')">Download .md</button>
      </div>
    </div>

    <!-- VIDEO / INSTA REEL TAB -->
    <div id="videoSection" class="card hidden">
      <div class="row">
        <input type="text" id="videoUrl" placeholder="Paste Instagram Reel URL, YouTube URL, or upload local video below..." />
        <select id="whisperModel" style="max-width: 165px;">
          <option value="tiny">Whisper: tiny</option>
          <option value="base" selected>Whisper: base</option>
          <option value="small">Whisper: small</option>
        </select>
        <button class="primary" id="btnRunVideo" onclick="processVideoUrl()">🎬 Extract Video</button>
      </div>
      <div class="row">
        <input type="file" id="uploadVideo" accept="video/*,audio/*" />
        <button class="secondary" onclick="uploadAndTranscribe()">Transcribe Local Video</button>
      </div>
      <div class="status" id="videoStatus">Ready — Supports Instagram Reels, YouTube & local MP4/MKV/MOV.</div>
      <div class="pills">
        <div class="pill" id="vChunks">Chunks: 0</div>
        <div class="pill" id="vWords">Words: 0</div>
        <div class="pill" id="vTokens">Tokens: 0</div>
      </div>
      <textarea id="videoOutput" readonly placeholder="Extracted video caption and Whisper transcript will appear here..."></textarea>
      <div class="row" style="margin-top:10px;">
        <button class="secondary" onclick="copyText('videoOutput')">Copy All</button>
        <button class="chunk" onclick="convertToChunks('video')">1. Convert to Chunks</button>
        <button class="secondary" id="btnDlVideoChunks" disabled onclick="downloadChunks('video')">2. Download Chunks (.json)</button>
        <button class="primary" onclick="downloadFile('videoOutput', 'video_transcript.md')">Download .md</button>
      </div>
    </div>
  </div>

  <script>
    let filesChunksJson = "";
    let videoChunksJson = "";

    function switchTab(tab) {
      document.getElementById('filesSection').classList.toggle('hidden', tab !== 'files');
      document.getElementById('videoSection').classList.toggle('hidden', tab !== 'video');
      document.getElementById('tabFilesBtn').classList.toggle('active', tab === 'files');
      document.getElementById('tabVideoBtn').classList.toggle('active', tab === 'video');
    }

    async function processSource() {
      const source = document.getElementById('sourceUrl').value.trim();
      const mode = document.getElementById('modeSelect').value;
      if (!source) return alert("Enter a GitHub URL or folder path first.");

      document.getElementById('filesStatus').innerText = "⏳ Fetching & bundling...";
      filesChunksJson = "";
      document.getElementById('btnDlFilesChunks').disabled = true;

      const fd = new FormData();
      fd.append("source", source);
      fd.append("mode", mode);

      const res = await fetch("/api/bundle-source", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        document.getElementById('filesStatus').innerText = "❌ Error";
        return alert(data.detail || "Failed to process source.");
      }

      document.getElementById('filesOutput').value = data.content;
      document.getElementById('pIncluded').innerText = "Included: " + data.included_count;
      document.getElementById('pChunks').innerText = "Chunks: 0";
      document.getElementById('pWords').innerText = "Words: " + data.total_words.toLocaleString();
      document.getElementById('pTokens').innerText = "Tokens: " + data.total_tokens.toLocaleString();
      document.getElementById('filesStatus').innerText = "✅ Done!";
    }

    async function uploadAndBundle() {
      const input = document.getElementById('uploadFiles');
      if (!input.files.length) return alert("Select one or more files first.");

      document.getElementById('filesStatus').innerText = "⏳ Converting uploaded files...";
      const fd = new FormData();
      for (const f of input.files) fd.append("files", f);

      const res = await fetch("/api/upload-bundle", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) return alert(data.detail || "Upload failed.");

      document.getElementById('filesOutput').value = data.content;
      document.getElementById('pIncluded').innerText = "Included: " + data.included_count;
      document.getElementById('pWords').innerText = "Words: " + data.total_words.toLocaleString();
      document.getElementById('pTokens').innerText = "Tokens: " + data.total_tokens.toLocaleString();
      document.getElementById('filesStatus').innerText = "✅ Files converted!";
    }

    async function processVideoUrl() {
      const url = document.getElementById('videoUrl').value.trim();
      const model = document.getElementById('whisperModel').value;
      if (!url) return alert("Paste a Reel or YouTube link first.");

      document.getElementById('videoStatus').innerText = "⏳ Downloading & transcribing with Whisper...";
      videoChunksJson = "";
      document.getElementById('btnDlVideoChunks').disabled = true;

      const fd = new FormData();
      fd.append("url", url);
      fd.append("model_size", model);

      const res = await fetch("/api/extract-video-url", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        document.getElementById('videoStatus').innerText = "❌ Error";
        return alert(data.detail || "Video extraction failed.");
      }

      document.getElementById('videoOutput').value = data.content;
      document.getElementById('vWords').innerText = "Words: " + data.word_count.toLocaleString();
      document.getElementById('vTokens').innerText = "Tokens: " + data.est_tokens.toLocaleString();
      document.getElementById('videoStatus').innerText = "✅ Extraction complete!";
    }

    async function uploadAndTranscribe() {
      const input = document.getElementById('uploadVideo');
      const model = document.getElementById('whisperModel').value;
      if (!input.files.length) return alert("Choose a video file first.");

      document.getElementById('videoStatus').innerText = "⏳ Transcribing uploaded video...";
      const fd = new FormData();
      fd.append("file", input.files[0]);
      fd.append("model_size", model);

      const res = await fetch("/api/upload-video", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) return alert(data.detail || "Video transcription failed.");

      document.getElementById('videoOutput').value = data.content;
      document.getElementById('vWords').innerText = "Words: " + data.word_count.toLocaleString();
      document.getElementById('vTokens').innerText = "Tokens: " + data.est_tokens.toLocaleString();
      document.getElementById('videoStatus').innerText = "✅ Transcription complete!";
    }

    async function convertToChunks(type) {
      const boxId = type === 'files' ? 'filesOutput' : 'videoOutput';
      const text = document.getElementById(boxId).value.trim();
      if (!text) return alert("Generate content first.");

      const fd = new FormData();
      fd.append("text", text);
      fd.append("source_name", type === 'files' ? 'filebundler_export' : 'video_transcript');

      const res = await fetch("/api/chunk-text", { method: "POST", body: fd });
      const data = await res.json();
      document.getElementById(boxId).value = data.chunks_json;

      if (type === 'files') {
        filesChunksJson = data.chunks_json;
        document.getElementById('pChunks').innerText = "Chunks: " + data.chunk_count;
        document.getElementById('btnDlFilesChunks').disabled = false;
      } else {
        videoChunksJson = data.chunks_json;
        document.getElementById('vChunks').innerText = "Chunks: " + data.chunk_count;
        document.getElementById('btnDlVideoChunks').disabled = false;
      }
    }

    function downloadChunks(type) {
      const content = type === 'files' ? filesChunksJson : videoChunksJson;
      if (!content) return;
      triggerDownload(content, type + "_rag_chunks.json", "application/json");
    }

    function downloadFile(boxId, filename) {
      const content = document.getElementById(boxId).value;
      if (!content) return alert("Nothing to download.");
      triggerDownload(content, filename, "text/markdown");
    }

    function triggerDownload(content, filename, mime) {
      const blob = new Blob([content], { type: mime });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
    }

    function copyText(boxId) {
      const el = document.getElementById(boxId);
      if (!el.value) return;
      navigator.clipboard.writeText(el.value);
      alert("Copied to clipboard!");
    }
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def home():
    return HTML_UI


@app.post("/api/bundle-source")
def api_bundle_source(source: str = Form(...), mode: str = Form("ai")):
    temp_dir = None
    try:
        if is_github_url(source):
            root_path, temp_dir, display_name = download_github_repo(source)
        else:
            p = Path(source.strip().strip('"')).resolve()
            if not p.exists():
                raise HTTPException(status_code=400, detail="Local path not found.")
            root_path = p
            display_name = p.name

        metrics = scan_project_metrics(str(root_path))
        valid_files = metrics["valid_files"]
        target_files = (
            valid_files
            if mode == "all"
            else [f for f in valid_files if is_ai_essential_file(f, root_path)]
        )
        if not target_files:
            raise HTTPException(status_code=400, detail="No matching files found.")

        return bundle_selected_files(
            str(root_path),
            target_files,
            mode_label="All Data" if mode == "all" else "AI Required Data",
            display_root_name=display_name,
            text_cache=metrics["text_cache"],
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if temp_dir and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/api/upload-bundle")
async def api_upload_bundle(files: list[UploadFile] = File(...)):
    temp_dir = Path(tempfile.mkdtemp(prefix="fb_web_upload_"))
    try:
        for f in files:
            dest = temp_dir / Path(f.filename).name
            dest.write_bytes(await f.read())

        metrics = scan_project_metrics(str(temp_dir))
        if not metrics["valid_files"]:
            raise HTTPException(status_code=400, detail="No supported files uploaded.")

        return bundle_selected_files(
            str(temp_dir),
            metrics["valid_files"],
            mode_label="Uploaded Files",
            display_root_name="Uploaded_Bundle",
            text_cache=metrics["text_cache"],
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/api/extract-video-url")
def api_extract_video_url(url: str = Form(...), model_size: str = Form("base")):
    try:
        return extract_from_video_url(url, model_size=model_size, include_timestamps=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/upload-video")
async def api_upload_video(file: UploadFile = File(...), model_size: str = Form("base")):
    temp_dir = Path(tempfile.mkdtemp(prefix="fb_web_vid_"))
    try:
        dest = temp_dir / Path(file.filename).name
        dest.write_bytes(await file.read())
        return extract_from_local_video(str(dest), model_size=model_size, include_timestamps=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@app.post("/api/chunk-text")
def api_chunk_text(text: str = Form(...), source_name: str = Form("export")):
    chunks_json = build_video_chunks_json(source_name, text, chunk_words=450, overlap_words=50)
    parsed = json.loads(chunks_json)
    return {"chunks_json": chunks_json, "chunk_count": len(parsed)}


if __name__ == "__main__":
    # 0.0.0.0 allows both your PC Chrome and your phone Chrome on Wi-Fi to connect
    uvicorn.run(app, host="0.0.0.0", port=8000)