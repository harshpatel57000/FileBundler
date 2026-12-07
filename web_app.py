import io
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
import uvicorn

from bundler_core import (
    build_rag_chunks_json,
    bundle_selected_files,
    download_github_repo,
    generate_tree_from_files,
    is_ai_essential_file,
    is_github_url,
    scan_project_metrics,
)
from video_extractor import (
    build_video_chunks_json,
    extract_from_local_video,
    extract_from_video_url,
)

app = FastAPI(title="FileBundler — Universal Data-to-AI Studio")

HTML_UI = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FileBundler — GitHub Repo &amp; Folder to AI Markdown, RAG Chunks &amp; Video Transcript Tool</title>
  <meta name="description" content="FileBundler converts GitHub repositories, complete local folders, ZIP projects, PDFs, Word/Excel documents, images (OCR), and Instagram Reels or videos into clean AI-ready Markdown, RAG JSON chunks, and folder path trees." />
  <meta name="keywords" content="FileBundler, File Bundler, folder to Markdown, GitHub repo to Markdown, code to AI prompt, RAG chunking tool, PDF to Markdown, video transcript extractor, folder structure generator, LLM context builder" />
  <meta name="robots" content="index, follow" />

  <!-- Open Graph / Social Preview -->
  <meta property="og:title" content="FileBundler — Universal Data-to-AI Studio" />
  <meta property="og:description" content="Turn GitHub repos, complete project folders, documents, images, and videos into AI-ready Markdown, RAG JSON chunks, or project ZIPs in 3 simple steps." />
  <meta property="og:url" content="https://filebundler.onrender.com" />
  <meta property="og:type" content="website" />

  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%230F766E'/%3E%3Cpath d='M16 7L7 11.5L16 16L25 11.5L16 7Z' fill='%23FDE047'/%3E%3Cpath d='M7 16.5L16 21L25 16.5' stroke='%23FFFFFF' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round' fill='none'/%3E%3Cpath d='M7 21L16 25.5L25 21' stroke='%23A7F3D0' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round' fill='none'/%3E%3C/svg%3E" />
  <style>
    :root {
      --bg: #FAFBF9;
      --band: #F1F6F3;
      --surface: #FFFFFF;
      --ink: #132A1E;
      --muted: #52665A;
      --emerald: #0F766E;
      --emerald-hover: #0D5E58;
      --mint-bg: #ECFDF5;
      --mint-border: #A7F3D0;
      --amber-bg: #FEF3C7;
      --amber-ink: #B45309;
      --line: #E2E8E4;
    }
    * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--ink); line-height: 1.5; }

    /* Minimal Top Header */
    header {
      background: rgba(250, 251, 249, 0.92);
      backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--line);
      padding: 14px 28px;
      display: flex; align-items: center; justify-content: space-between;
      position: sticky; top: 0; z-index: 30;
    }
    .brand {
      display: flex; align-items: center; gap: 10px;
      font-weight: 800; font-size: 19px; cursor: pointer;
    }
    .brand-dot {
      width: 30px; height: 30px; border-radius: 8px; background: var(--emerald);
      color: #FFF; display: grid; place-items: center;
    }
    .header-right { display: flex; align-items: center; gap: 12px; }
    .header-hint { font-size: 13px; color: var(--muted); font-weight: 600; }

    /* Welcome Page */
    .welcome-wrap {
      max-width: 1040px; margin: 38px auto 48px; padding: 0 22px;
    }
    .welcome-hero {
      background: var(--band); border-radius: 24px; padding: 48px 40px;
      text-align: center; position: relative; overflow: hidden;
    }
    .welcome-pill {
      display: inline-block; background: var(--amber-bg); color: var(--amber-ink);
      font-weight: 800; font-size: 12px; padding: 5px 14px; border-radius: 999px;
      letter-spacing: 0.5px; text-transform: uppercase; margin-bottom: 16px;
    }
    .welcome-hero h1 {
      font-size: clamp(28px, 4.2vw, 44px); font-weight: 800;
      margin: 0 auto 14px; max-width: 760px; letter-spacing: -0.7px; line-height: 1.15;
    }
    .welcome-hero p {
      color: var(--muted); font-size: 16px; max-width: 640px; margin: 0 auto 24px;
    }
    .keyword-strip {
      display: flex; flex-wrap: wrap; gap: 8px; justify-content: center;
      max-width: 740px; margin: 0 auto 28px;
    }
    .kw-badge {
      background: var(--surface); border: 1px solid var(--line);
      color: var(--muted); font-size: 12px; font-weight: 700;
      padding: 5px 12px; border-radius: 999px;
    }
    .welcome-cta-row {
      display: flex; flex-wrap: wrap; gap: 12px; justify-content: center;
    }
    .btn-lg {
      padding: 14px 26px; font-size: 15px; border-radius: 12px; font-weight: 700;
    }
    .welcome-features {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
      gap: 14px; margin-top: 24px;
    }
    .wf-card {
      background: var(--surface); border: 1px solid var(--line);
      border-radius: 16px; padding: 20px; text-align: left;
    }
    .wf-icon {
      width: 36px; height: 36px; border-radius: 10px; background: var(--mint-bg);
      color: var(--emerald); display: grid; place-items: center;
      font-size: 18px; margin-bottom: 10px;
    }
    .wf-card h3 { margin: 0 0 6px; font-size: 15.5px; font-weight: 800; }
    .wf-card p { margin: 0; font-size: 13px; color: var(--muted); }

    /* Studio Hero Banner */
    .hero {
      max-width: 1060px; margin: 26px auto 12px; padding: 0 20px;
    }
    .hero h1 {
      font-size: clamp(24px, 3.2vw, 34px); font-weight: 800;
      margin: 0 0 6px; letter-spacing: -0.5px; color: var(--ink);
    }
    .hero p { margin: 0; color: var(--muted); font-size: 15px; }

    /* Open Tonal Step Bands */
    .step-band {
      max-width: 1060px; margin: 18px auto; padding: 24px 26px;
      background: var(--band); border-radius: 18px;
    }
    .step-band.alt { background: var(--surface); border: 1px solid var(--line); }

    .step-header {
      display: flex; align-items: center; gap: 12px; margin-bottom: 16px;
    }
    .step-badge {
      background: var(--amber-bg); color: var(--amber-ink);
      font-weight: 800; font-size: 12px; padding: 4px 11px;
      border-radius: 999px; letter-spacing: 0.4px; text-transform: uppercase;
    }
    .step-title { font-size: 18px; font-weight: 800; margin: 0; }
    .step-sub { font-size: 13.5px; color: var(--muted); margin: 2px 0 0; }

    /* Source Type Pills */
    .source-grid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 10px; margin-bottom: 16px;
    }
    .choice-pill {
      background: var(--surface); padding: 13px 15px; border-radius: 12px;
      cursor: pointer; border: 2px solid transparent;
      transition: all 0.15s ease; text-align: left;
    }
    .choice-pill:hover { background: #F8FAF9; }
    .choice-pill.active {
      background: var(--mint-bg); border-color: var(--emerald);
    }
    .choice-title { font-weight: 700; font-size: 14px; display: block; color: var(--ink); }
    .choice-desc { font-size: 12px; color: var(--muted); display: block; margin-top: 2px; }

    /* Inputs & Buttons */
    .input-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
    input[type="text"], select {
      flex: 1; min-width: 240px; padding: 12px 15px;
      border-radius: 10px; border: 1px solid #CBD5CE;
      background: var(--surface); font-size: 14px; color: var(--ink);
    }
    input:focus, select:focus, textarea:focus { outline: none; border-color: var(--emerald); }

    button {
      padding: 11px 18px; border-radius: 10px; font-weight: 700; font-size: 13.5px;
      cursor: pointer; border: none; background: #E2ECE6; color: var(--ink);
      transition: all 0.15s ease;
    }
    button:hover:not(:disabled) { background: #D3E2D9; }
    button.primary { background: var(--emerald); color: #FFFFFF; }
    button.primary:hover:not(:disabled) { background: var(--emerald-hover); }
    button:disabled { opacity: 0.45; cursor: not-allowed; }

    /* Drop Zone & Upload Actions */
    .drop-area {
      background: var(--surface); border-radius: 12px; padding: 22px;
      text-align: center; cursor: pointer; border: 2px dashed #9DB5A6;
      transition: all 0.15s ease;
    }
    .drop-area:hover, .drop-area.dragover {
      background: var(--mint-bg); border-color: var(--emerald);
    }
    .upload-btn-row {
      display: flex; flex-wrap: wrap; gap: 10px; justify-content: center; margin-top: 12px;
    }

    /* Step 2: File Selection Controls */
    .filter-modes {
      display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px;
    }
    .mode-btn {
      background: var(--surface); color: var(--ink); padding: 9px 14px;
      border-radius: 999px; font-size: 13px; border: 1.5px solid transparent;
    }
    .mode-btn.active {
      background: var(--mint-bg); border-color: var(--emerald); color: var(--emerald);
    }

    .tree-container {
      background: var(--surface); border-radius: 12px; padding: 12px 14px;
      max-height: 280px; overflow-y: auto;
    }
    .tree-row {
      display: flex; align-items: center; justify-content: space-between;
      padding: 6px 8px; border-radius: 7px; font-size: 13px;
    }
    .tree-row:hover { background: #F4F8F6; }
    .tree-left { display: flex; align-items: center; gap: 9px; font-family: Consolas, monospace; }
    .tree-meta { font-size: 11.5px; color: var(--muted); font-family: Consolas, monospace; }
    .ai-tag {
      background: var(--amber-bg); color: var(--amber-ink);
      font-size: 10.5px; font-weight: 700; padding: 2px 7px; border-radius: 999px;
      font-family: 'Segoe UI', sans-serif;
    }

    .live-summary {
      margin-top: 12px; display: flex; flex-wrap: wrap; gap: 14px;
      font-size: 13px; font-weight: 700; color: var(--emerald);
    }

    /* Step 3: Output Format Cards & Preview */
    .format-grid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 10px; margin-bottom: 16px;
    }
    textarea {
      width: 100%; height: 340px; border-radius: 12px; border: 1px solid var(--line);
      background: #F8FAF9; padding: 14px; font-family: Consolas, monospace;
      font-size: 12.5px; color: var(--ink); resize: vertical;
    }
    .action-bar {
      display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; align-items: center;
    }
    .status-msg { font-size: 13px; font-weight: 600; color: var(--emerald); margin-top: 10px; }
    .hidden { display: none !important; }

    #toast {
      position: fixed; bottom: 22px; right: 22px; background: var(--ink); color: #FFF;
      padding: 11px 18px; border-radius: 10px; font-weight: 600; font-size: 13.5px;
      opacity: 0; pointer-events: none; transition: opacity 0.25s ease; z-index: 99;
    }
    #toast.show { opacity: 1; }
  </style>
</head>
<body>

  <header>
    <div class="brand" onclick="showWelcomePage()">
      <div class="brand-dot" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
          <path d="M12 3L3 7.5L12 12L21 7.5L12 3Z" fill="#FDE047"/>
          <path d="M3 12L12 16.5L21 12" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
          <path d="M3 16.5L12 21L21 16.5" stroke="#A7F3D0" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      </div>
      <span>FileBundler</span>
    </div>
    <div class="header-right">
      <span class="header-hint" id="headerHint">Universal Data-to-AI Studio</span>
      <button id="btnBackWelcome" class="hidden" style="padding:7px 13px; font-size:12.5px;" onclick="showWelcomePage()">← Welcome Page</button>
    </div>
  </header>

  <!-- ========================================================= -->
  <!-- WELCOME PAGE                                              -->
  <!-- ========================================================= -->
  <main id="welcomePage" class="welcome-wrap">
    <div class="welcome-hero">
      <span class="welcome-pill">Universal Data-to-AI Studio</span>
      <h1>Bundle Code, Folders &amp; Videos into Clean AI-Ready Context</h1>
      <p>
        FileBundler converts public GitHub repositories, complete local project folders, ZIP files, PDFs, Office documents,
        and video transcripts into structured Markdown, RAG chunks, or file path trees in seconds.
      </p>

      <div class="keyword-strip">
        <span class="kw-badge">Complete Folder Upload</span>
        <span class="kw-badge">GitHub Repo to Markdown</span>
        <span class="kw-badge">Code to AI Prompt</span>
        <span class="kw-badge">RAG JSON Chunking</span>
        <span class="kw-badge">PDF &amp; Office Extractor</span>
        <span class="kw-badge">Image OCR</span>
        <span class="kw-badge">Video &amp; Reel Transcripts</span>
        <span class="kw-badge">File Path Structure Tree</span>
      </div>

      <div class="welcome-cta-row">
        <button class="primary btn-lg" onclick="enterStudio('github')">Start Bundling Now →</button>
        <button class="btn-lg" onclick="enterStudio('files')">Upload Folder or Files</button>
      </div>
    </div>

    <div class="welcome-features">
      <div class="wf-card">
        <div class="wf-icon">📁</div>
        <h3>Complete Folder &amp; GitHub</h3>
        <p>Select an entire local folder, drop a .zip project, or paste a GitHub link while keeping full directory paths.</p>
      </div>
      <div class="wf-card">
        <div class="wf-icon">📄</div>
        <h3>PDF, Office &amp; Image OCR</h3>
        <p>Drop PDFs, Word, Excel, or screenshots to extract clean, structured text ready for any LLM prompt.</p>
      </div>
      <div class="wf-card">
        <div class="wf-icon">🎬</div>
        <h3>Video &amp; Reel Transcripts</h3>
        <p>Extract captions and speech transcripts from video links or local audio/video recordings.</p>
      </div>
      <div class="wf-card">
        <div class="wf-icon">🌳</div>
        <h3>Flexible Exports &amp; Folders</h3>
        <p>Download AI Markdown, RAG JSON chunks, file path structure trees, or unpack Markdown back into a ZIP folder.</p>
      </div>
    </div>
  </main>

  <!-- ========================================================= -->
  <!-- 3-STEP WORKSPACE STUDIO                                   -->
  <!-- ========================================================= -->
  <div id="studioPage" class="hidden">
    <section class="hero">
      <h1>Turn Any Project, Folder, Document, or Video into AI-Ready Data</h1>
      <p>Follow the 3 guided steps below—no technical setup required.</p>
    </section>

    <!-- STEP 1: WHAT DO YOU WANT TO ADD? -->
    <section class="step-band">
      <div class="step-header">
        <span class="step-badge">Step 1</span>
        <div>
          <h2 class="step-title">What do you want to add?</h2>
          <p class="step-sub">Choose your source type below and load your folder, files, or link.</p>
        </div>
      </div>

      <div class="source-grid">
        <div class="choice-pill active" id="srcGithub" onclick="selectSourceType('github')">
          <span class="choice-title">🌐 GitHub Repository</span>
          <span class="choice-desc">Paste any public GitHub project link</span>
        </div>
        <div class="choice-pill" id="srcFiles" onclick="selectSourceType('files')">
          <span class="choice-title">📁 Local Folder, ZIP &amp; Docs</span>
          <span class="choice-desc">Upload a complete folder, .zip, PDFs, Office, or Code</span>
        </div>
        <div class="choice-pill" id="srcVideo" onclick="selectSourceType('video')">
          <span class="choice-title">🎬 Video or Insta Reel</span>
          <span class="choice-desc">Extract captions &amp; speech transcript</span>
        </div>
        <div class="choice-pill" id="srcUnbundle" onclick="selectSourceType('unbundle')">
          <span class="choice-title">📦 Bundled Markdown (.md)</span>
          <span class="choice-desc">Convert a single .md file back into a folder</span>
        </div>
      </div>

      <!-- Input Panel A: GitHub -->
      <div id="panelGithub" class="input-row">
        <input type="text" id="githubUrl" placeholder="Paste public GitHub URL here (e.g. https://github.com/username/repository)" onkeydown="if(event.key==='Enter') loadGithub()" />
        <button class="primary" id="btnLoadGithub" onclick="loadGithub()">Load Repository →</button>
      </div>

      <!-- Input Panel B: Upload Complete Folder or Files -->
      <div id="panelFiles" class="hidden">
        <div class="drop-area" id="dropZone">
          <strong>📂 Drag &amp; drop an entire folder, .zip archive, or multiple files right here</strong>
          <div style="font-size:12.5px; color:var(--muted); margin-top:4px;">Preserves full subfolder paths across code, .zip, .pdf, .docx, .xlsx, .png/.jpg (OCR), and .md</div>
          <div class="upload-btn-row">
            <button type="button" class="primary" onclick="document.getElementById('localFolderInput').click()">📁 Choose Complete Folder</button>
            <button type="button" onclick="document.getElementById('localFilesInput').click()">📄 Choose Individual Files / .zip</button>
          </div>
          <input type="file" id="localFolderInput" webkitdirectory directory multiple class="hidden" onchange="uploadFromInput(this)" />
          <input type="file" id="localFilesInput" multiple class="hidden" onchange="uploadFromInput(this)" />
        </div>
      </div>

      <!-- Input Panel C: Video / Reel -->
      <div id="panelVideo" class="hidden">
        <div class="input-row" style="margin-bottom:10px;">
          <input type="text" id="videoUrl" placeholder="Paste Instagram Reel URL or YouTube link..." onkeydown="if(event.key==='Enter') loadVideoUrl()" />
          <select id="whisperModel" style="max-width:170px;">
            <option value="tiny">Fast (tiny)</option>
            <option value="base" selected>Balanced (base)</option>
            <option value="small">Accurate (small)</option>
          </select>
          <button class="primary" id="btnLoadVideo" onclick="loadVideoUrl()">Extract Video →</button>
        </div>
        <div class="drop-area" style="padding:14px;" onclick="document.getElementById('localVideoInput').click()">
          <span>🎥 Or click here to upload a local video/audio file (.mp4, .mkv, .mov, .mp3)</span>
          <input type="file" id="localVideoInput" accept="video/*,audio/*" class="hidden" onchange="uploadLocalVideo()" />
        </div>
      </div>

      <!-- Input Panel D: Unbundle Markdown -->
      <div id="panelUnbundle" class="hidden">
        <div class="input-row" style="margin-bottom:8px;">
          <input type="text" id="unbundleFolderName" value="Reconstructed_Project" placeholder="Output folder name..." style="max-width:280px;" />
          <button class="primary" onclick="downloadUnbundledZip()">📁 Convert &amp; Download Folder (.zip)</button>
        </div>
        <textarea id="unbundleMdInput" style="height:160px;" placeholder="Paste your bundled Markdown text (containing ### `path/to/file.ext` code blocks) here..."></textarea>
      </div>

      <div class="status-msg" id="step1Status"></div>
    </section>

    <!-- STEP 2: WHICH FILES DO YOU WANT TO INCLUDE? -->
    <section class="step-band alt" id="step2Section">
      <div class="step-header">
        <span class="step-badge">Step 2</span>
        <div>
          <h2 class="step-title">Which files do you want to include?</h2>
          <p class="step-sub">Use Smart AI Filter to save tokens, include everything, or check specific files manually.</p>
        </div>
      </div>

      <div class="filter-modes">
        <button class="mode-btn active" id="modeAiBtn" onclick="applySelectionMode('ai')">⚡ Smart AI Filter (Recommended)</button>
        <button class="mode-btn" id="modeAllBtn" onclick="applySelectionMode('all')">📦 Include Everything</button>
        <button class="mode-btn" id="modeCustomBtn" onclick="applySelectionMode('custom')">☑️ Pick Specific Files Manually</button>
        <input type="text" id="fileSearchInput" placeholder="🔍 Filter files by name or folder..." oninput="renderFileList()" style="max-width:260px; padding:8px 12px;" />
      </div>

      <div class="tree-container" id="fileTreeContainer">
        <div style="color:var(--muted); font-size:13.5px; padding:12px;">
          Load a GitHub repository, complete folder, or files in <strong>Step 1</strong> to see and select your files here.
        </div>
      </div>

      <div class="live-summary" id="liveSummaryBar">
        <span>Selected Files: 0 / 0</span>
        <span>Words: 0</span>
        <span>Estimated Tokens: ~0</span>
      </div>
    </section>

    <!-- STEP 3: WHAT OUTPUT FORMAT DO YOU NEED? -->
    <section class="step-band">
      <div class="step-header">
        <span class="step-badge">Step 3</span>
        <div>
          <h2 class="step-title">What output format do you need?</h2>
          <p class="step-sub">Pick how you want your data formatted, preview it live, and copy or download.</p>
        </div>
      </div>

      <div class="format-grid">
        <div class="choice-pill active" id="fmtMd" onclick="selectOutputFormat('md')">
          <span class="choice-title">📝 AI Markdown (.md)</span>
          <span class="choice-desc">Best for ChatGPT, Claude &amp; Gemini prompts</span>
        </div>
        <div class="choice-pill" id="fmtChunks" onclick="selectOutputFormat('chunks')">
          <span class="choice-title">🧩 RAG JSON Chunks (.json)</span>
          <span class="choice-desc">450-word overlapping chunks for vector DBs</span>
        </div>
        <div class="choice-pill" id="fmtTree" onclick="selectOutputFormat('tree')">
          <span class="choice-title">🌳 File Path Structure Only</span>
          <span class="choice-desc">Clean folder &amp; file hierarchy tree (.txt)</span>
        </div>
        <div class="choice-pill" id="fmtTxt" onclick="selectOutputFormat('txt')">
          <span class="choice-title">📄 Plain Text (.txt)</span>
          <span class="choice-desc">Universal plain text bundle</span>
        </div>
        <div class="choice-pill" id="fmtZip" onclick="selectOutputFormat('zip')">
          <span class="choice-title">📁 Project Folder (.zip)</span>
          <span class="choice-desc">Download selected files as a real folder</span>
        </div>
      </div>

      <textarea id="outputPreview" readonly placeholder="Your converted output (Markdown, RAG Chunks, or File Path Structure) will appear here..."></textarea>

      <div class="action-bar">
        <button onclick="copyOutput()">📋 Copy Output</button>
        <button class="primary" id="btnDownloadMain" onclick="downloadCurrentOutput()">⬇️ Download Markdown (.md)</button>
      </div>
    </section>
  </div>

  <div id="toast"></div>

  <script>
    let currentSourceType = 'github';
    let currentSelectionMode = 'ai';
    let currentOutputFormat = 'md';

    let sessionId = null;
    let projectName = 'FileBundler_Export';
    let loadedFiles = [];
    let currentOutputText = '';

    const IGNORED_DIRS = new Set([
      '.git', 'node_modules', '__pycache__', '.venv', 'venv', 'env',
      'build', 'dist', '.next', '.gradle', '.idea', '.vscode', 'target', 'bin', 'obj'
    ]);

    function isIgnoredClientPath(relPath) {
      const parts = relPath.split('/');
      return parts.some(part => IGNORED_DIRS.has(part) || (part.startsWith('.') && part !== '.github' && part !== '.env.example'));
    }

    function showToast(msg) {
      const t = document.getElementById('toast');
      t.innerText = msg;
      t.classList.add('show');
      setTimeout(() => t.classList.remove('show'), 2800);
    }

    // Page Switching: Welcome <-> 3-Step Studio
    function showWelcomePage() {
      document.getElementById('welcomePage').classList.remove('hidden');
      document.getElementById('studioPage').classList.add('hidden');
      document.getElementById('btnBackWelcome').classList.add('hidden');
      document.getElementById('headerHint').innerText = 'Universal Data-to-AI Studio';
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    function enterStudio(initialSource = 'github') {
      document.getElementById('welcomePage').classList.add('hidden');
      document.getElementById('studioPage').classList.remove('hidden');
      document.getElementById('btnBackWelcome').classList.remove('hidden');
      document.getElementById('headerHint').innerText = '3 Simple Steps: Add Input → Pick Files → Download AI Data';
      selectSourceType(initialSource);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    // Step 1: Switch Source Type
    function selectSourceType(type) {
      currentSourceType = type;
      ['github', 'files', 'video', 'unbundle'].forEach(t => {
        document.getElementById('src' + t.charAt(0).toUpperCase() + t.slice(1)).classList.toggle('active', t === type);
        document.getElementById('panel' + t.charAt(0).toUpperCase() + t.slice(1)).classList.toggle('hidden', t !== type);
      });
      document.getElementById('step2Section').classList.toggle('hidden', type === 'video' || type === 'unbundle');
    }

    // Recursive Folder & File Drag-and-Drop Support
    const dropZone = document.getElementById('dropZone');
    dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('dragover'); });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
    dropZone.addEventListener('drop', async e => {
      e.preventDefault();
      dropZone.classList.remove('dragover');

      const items = e.dataTransfer.items;
      if (items && items.length && items[0].webkitGetAsEntry) {
        const collected = [];
        const traverseEntry = async (entry, prefix = '') => {
          if (entry.isFile) {
            const file = await new Promise(res => entry.file(res));
            const relPath = prefix ? `${prefix}/${file.name}` : file.name;
            if (!isIgnoredClientPath(relPath)) {
              collected.push({ file, relPath });
            }
          } else if (entry.isDirectory) {
            if (IGNORED_DIRS.has(entry.name) || (entry.name.startsWith('.') && entry.name !== '.github')) return;
            const reader = entry.createReader();
            const readBatch = () => new Promise(res => reader.readEntries(res));
            let entries = [];
            let batch;
            do {
              batch = await readBatch();
              entries = entries.concat(batch);
            } while (batch.length > 0);

            const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
            for (const child of entries) {
              await traverseEntry(child, nextPrefix);
            }
          }
        };

        for (let i = 0; i < items.length; i++) {
          const entry = items[i].webkitGetAsEntry();
          if (entry) await traverseEntry(entry, '');
        }
        if (collected.length) {
          await sendFileEntries(collected);
          return;
        }
      }

      if (e.dataTransfer.files.length) {
        const list = Array.from(e.dataTransfer.files).map(f => ({
          file: f,
          relPath: f.webkitRelativePath || f.name
        }));
        await sendFileEntries(list);
      }
    });

    async function uploadFromInput(inputEl) {
      if (!inputEl.files.length) return;
      const list = [];
      for (const f of inputEl.files) {
        const relPath = (f.webkitRelativePath || f.name).replace(/\\\\/g, '/');
        if (!isIgnoredClientPath(relPath)) {
          list.push({ file: f, relPath });
        }
      }
      inputEl.value = '';
      await sendFileEntries(list);
    }

    async function sendFileEntries(fileEntries) {
      if (!fileEntries.length) {
        return showToast('No valid non-ignored files found in that folder.');
      }

      const status = document.getElementById('step1Status');
      status.innerText = `⏳ Uploading & scanning ${fileEntries.length} file(s) with folder structure...`;

      try {
        const fd = new FormData();
        const relPaths = [];
        for (const item of fileEntries) {
          fd.append('files', item.file, item.file.name);
          relPaths.push(item.relPath);
        }
        fd.append('rel_paths', JSON.stringify(relPaths));

        const res = await fetch('/api/scan-upload', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Upload failed.');

        sessionId = data.session_id;
        projectName = data.project_name || 'Uploaded_Folder';
        loadedFiles = data.files.map(f => ({ ...f, selected: f.is_ai }));
        if (!loadedFiles.some(f => f.selected)) {
          loadedFiles.forEach(f => f.selected = true);
          currentSelectionMode = 'all';
        } else {
          currentSelectionMode = 'ai';
        }
        updateModeButtons();
        renderFileList();
        status.innerText = `✅ Loaded '${projectName}' (${loadedFiles.length} valid files found).`;
        await regenerateOutput();
      } catch (err) {
        status.innerText = '';
        alert(err.message);
      }
    }

    // Load GitHub Repo
    async function loadGithub() {
      const url = document.getElementById('githubUrl').value.trim();
      if (!url) return showToast('Please paste a GitHub repository link first.');

      const btn = document.getElementById('btnLoadGithub');
      const status = document.getElementById('step1Status');
      btn.disabled = true;
      status.innerText = '⏳ Downloading and scanning repository files...';

      try {
        const fd = new FormData();
        fd.append('source', url);
        const res = await fetch('/api/scan-github', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Failed to load repository.');

        sessionId = data.session_id;
        projectName = data.project_name.replace('/', '_');
        loadedFiles = data.files.map(f => ({ ...f, selected: f.is_ai }));
        currentSelectionMode = 'ai';
        updateModeButtons();
        renderFileList();
        status.innerText = `✅ Loaded ${data.project_name} (${loadedFiles.length} valid files found).`;
        await regenerateOutput();
      } catch (err) {
        status.innerText = '';
        alert(err.message);
      } finally {
        btn.disabled = false;
      }
    }

    // Video & Reel Extraction
    async function loadVideoUrl() {
      const url = document.getElementById('videoUrl').value.trim();
      const model = document.getElementById('whisperModel').value;
      if (!url) return showToast('Paste an Instagram Reel or YouTube URL first.');

      const btn = document.getElementById('btnLoadVideo');
      const status = document.getElementById('step1Status');
      btn.disabled = true;
      status.innerText = '⏳ Downloading audio & transcribing with Whisper AI...';

      try {
        const fd = new FormData();
        fd.append('url', url);
        fd.append('model_size', model);
        const res = await fetch('/api/extract-video-url', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Video extraction failed.');

        sessionId = null;
        projectName = 'video_transcript';
        currentOutputText = data.content;
        document.getElementById('outputPreview').value = currentOutputText;
        status.innerText = `✅ Video extracted (${data.word_count.toLocaleString()} words).`;
        if (currentOutputFormat === 'chunks') await regenerateOutput();
      } catch (err) {
        status.innerText = '';
        alert(err.message);
      } finally {
        btn.disabled = false;
      }
    }

    async function uploadLocalVideo() {
      const input = document.getElementById('localVideoInput');
      const model = document.getElementById('whisperModel').value;
      if (!input.files.length) return;

      const status = document.getElementById('step1Status');
      status.innerText = '⏳ Transcribing uploaded video...';

      try {
        const fd = new FormData();
        fd.append('file', input.files[0]);
        fd.append('model_size', model);
        const res = await fetch('/api/upload-video', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Transcription failed.');

        sessionId = null;
        projectName = 'video_transcript';
        currentOutputText = data.content;
        document.getElementById('outputPreview').value = currentOutputText;
        status.innerText = `✅ Transcription complete (${data.word_count.toLocaleString()} words).`;
        if (currentOutputFormat === 'chunks') await regenerateOutput();
      } catch (err) {
        status.innerText = '';
        alert(err.message);
      }
    }

    // Step 2: File Selection Logic
    function updateModeButtons() {
      document.getElementById('modeAiBtn').classList.toggle('active', currentSelectionMode === 'ai');
      document.getElementById('modeAllBtn').classList.toggle('active', currentSelectionMode === 'all');
      document.getElementById('modeCustomBtn').classList.toggle('active', currentSelectionMode === 'custom');
    }

    function applySelectionMode(mode) {
      currentSelectionMode = mode;
      updateModeButtons();
      if (mode === 'ai') {
        loadedFiles.forEach(f => f.selected = f.is_ai);
      } else if (mode === 'all') {
        loadedFiles.forEach(f => f.selected = true);
      }
      renderFileList();
      regenerateOutput();
    }

    function toggleSingleFile(index) {
      currentSelectionMode = 'custom';
      updateModeButtons();
      loadedFiles[index].selected = !loadedFiles[index].selected;
      renderFileList();
      regenerateOutput();
    }

    function renderFileList() {
      const container = document.getElementById('fileTreeContainer');
      const query = document.getElementById('fileSearchInput').value.trim().toLowerCase();

      if (!loadedFiles.length) {
        container.innerHTML = '<div style="color:var(--muted); padding:10px;">No files loaded yet.</div>';
        return;
      }

      let html = '';
      let selCount = 0, totalWords = 0, totalTokens = 0;

      loadedFiles.forEach((f, idx) => {
        if (f.selected) {
          selCount++;
          totalWords += f.words;
          totalTokens += f.tokens;
        }
        if (query && !f.rel_path.toLowerCase().includes(query)) return;

        html += `
          <div class="tree-row">
            <label class="tree-left" style="cursor:pointer;">
              <input type="checkbox" ${f.selected ? 'checked' : ''} onchange="toggleSingleFile(${idx})" />
              <span>${f.rel_path}</span>
              ${f.is_ai ? '<span class="ai-tag">AI Core</span>' : ''}
            </label>
            <span class="tree-meta">${f.words.toLocaleString()}w / ${f.tokens.toLocaleString()}t</span>
          </div>
        `;
      });

      container.innerHTML = html || '<div style="color:var(--muted); padding:10px;">No files match your search.</div>';
      document.getElementById('liveSummaryBar').innerHTML = `
        <span>Selected Files: ${selCount} / ${loadedFiles.length}</span>
        <span>Words: ${totalWords.toLocaleString()}</span>
        <span>Estimated Tokens: ~${totalTokens.toLocaleString()}</span>
      `;
    }

    // Step 3: Output Format & Generation
    function selectOutputFormat(fmt) {
      currentOutputFormat = fmt;
      ['md', 'chunks', 'tree', 'txt', 'zip'].forEach(f => {
        document.getElementById('fmt' + f.charAt(0).toUpperCase() + f.slice(1)).classList.toggle('active', f === fmt);
      });

      const btn = document.getElementById('btnDownloadMain');
      const labels = {
        md: '⬇️ Download Markdown (.md)',
        chunks: '⬇️ Download RAG Chunks (.json)',
        tree: '⬇️ Download File Path Structure (.txt)',
        txt: '⬇️ Download Plain Text (.txt)',
        zip: '📁 Download Project Folder (.zip)'
      };
      btn.innerText = labels[fmt];
      regenerateOutput();
    }

    async function regenerateOutput() {
      const box = document.getElementById('outputPreview');

      if (!sessionId) {
        if (!currentOutputText) return;
        if (currentOutputFormat === 'chunks') {
          const fd = new FormData();
          fd.append('text', currentOutputText);
          fd.append('source_name', projectName);
          const res = await fetch('/api/chunk-text', { method: 'POST', body: fd });
          const data = await res.json();
          box.value = data.chunks_json;
        } else {
          box.value = currentOutputText;
        }
        return;
      }

      const selectedPaths = loadedFiles.filter(f => f.selected).map(f => f.rel_path);
      if (!selectedPaths.length) {
        box.value = 'Select at least one file in Step 2 to generate output.';
        return;
      }

      const fd = new FormData();
      fd.append('session_id', sessionId);
      fd.append('selected_paths', JSON.stringify(selectedPaths));
      fd.append('output_format', currentOutputFormat);

      const res = await fetch('/api/render-session', { method: 'POST', body: fd });
      const data = await res.json();
      if (res.ok) {
        box.value = data.content;
      }
    }

    async function downloadCurrentOutput() {
      if (currentOutputFormat === 'zip') {
        if (!sessionId) return showToast('Load a GitHub repository or folder first.');
        const selectedPaths = loadedFiles.filter(f => f.selected).map(f => f.rel_path);
        if (!selectedPaths.length) return showToast('Select at least one file in Step 2.');

        const fd = new FormData();
        fd.append('session_id', sessionId);
        fd.append('selected_paths', JSON.stringify(selectedPaths));
        const res = await fetch('/api/download-session-zip', { method: 'POST', body: fd });
        if (!res.ok) return alert('Could not create ZIP archive.');

        const blob = await res.blob();
        triggerDownloadBlob(blob, `${projectName}.zip`);
        showToast('Project folder ZIP downloaded!');
        return;
      }

      const text = document.getElementById('outputPreview').value;
      if (!text) return showToast('Generate output in Steps 1 & 2 first.');

      const extMap = {
        md: [`${projectName}_ai_ready.md`, 'text/markdown'],
        chunks: [`${projectName}_rag_chunks.json`, 'application/json'],
        tree: [`${projectName}_file_paths.txt`, 'text/plain'],
        txt: [`${projectName}_ai_ready.txt`, 'text/plain']
      };
      const [filename, mime] = extMap[currentOutputFormat];
      triggerDownloadBlob(new Blob([text], { type: mime }), filename);
      showToast(`Downloaded ${filename}`);
    }

    async function downloadUnbundledZip() {
      const md = document.getElementById('unbundleMdInput').value.trim();
      const name = document.getElementById('unbundleFolderName').value.trim() || 'Reconstructed_Project';
      if (!md) return showToast('Paste bundled Markdown first.');

      const fd = new FormData();
      fd.append('markdown_text', md);
      fd.append('project_name', name);
      const res = await fetch('/api/unbundle-zip', { method: 'POST', body: fd });
      if (!res.ok) {
        const err = await res.json();
        return alert(err.detail || 'Could not unbundle Markdown.');
      }
      const blob = await res.blob();
      triggerDownloadBlob(blob, name.replace(/[^\\w\\-]+/g, '_') + '.zip');
      showToast('Reconstructed folder ZIP downloaded!');
    }

    function triggerDownloadBlob(blob, filename) {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
    }

    function copyOutput() {
      const text = document.getElementById('outputPreview').value;
      if (!text) return showToast('Nothing to copy yet.');
      navigator.clipboard.writeText(text);
      showToast('Copied to clipboard!');
    }
  </script>
</body>
</html>
"""

SESSIONS: dict[str, dict] = {}


def _cleanup_old_sessions(max_keep: int = 12):
    while len(SESSIONS) > max_keep:
        oldest_key = next(iter(SESSIONS))
        info = SESSIONS.pop(oldest_key, {})
        temp_dir = info.get("temp_dir")
        if temp_dir and Path(temp_dir).exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


def _safe_rel_path(raw_path: str) -> Path | None:
    clean = raw_path.replace("\\", "/").strip().lstrip("/")
    if not clean:
        return None
    parts = [p for p in Path(clean).parts if p not in ("", ".", "..")]
    if not parts:
        return None
    return Path(*parts)


@app.get("/", response_class=HTMLResponse)
def home():
    return HTML_UI


@app.get("/robots.txt", response_class=Response)
def robots_txt():
    content = "User-agent: *\nAllow: /\nSitemap: https://filebundler.onrender.com/sitemap.xml\n"
    return Response(content=content, media_type="text/plain")


@app.get("/sitemap.xml", response_class=Response)
def sitemap_xml():
    content = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://filebundler.onrender.com/</loc>
    <changefreq>weekly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>"""
    return Response(content=content, media_type="application/xml")


@app.get("/google25945c504d7eba34.html", response_class=HTMLResponse)
def google_verification():
    return "google-site-verification: google25945c504d7eba34.html"


@app.post("/api/scan-github")
def api_scan_github(source: str = Form(...)):
    if not is_github_url(source):
        raise HTTPException(status_code=400, detail="Please enter a valid public GitHub repository URL.")

    try:
        root_path, temp_dir, display_name = download_github_repo(source)
        metrics = scan_project_metrics(str(root_path))
        if not metrics["valid_files"]:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise HTTPException(status_code=400, detail="No readable files found in this repository.")

        session_id = temp_dir.name
        files_meta = []
        for fpath in metrics["valid_files"]:
            rel_path = fpath.relative_to(root_path).as_posix()
            w, t = metrics["file_stats"][fpath]
            files_meta.append({
                "rel_path": rel_path,
                "words": w,
                "tokens": t,
                "is_ai": is_ai_essential_file(fpath, root_path),
            })

        SESSIONS[session_id] = {
            "root_path": root_path,
            "temp_dir": temp_dir,
            "display_name": display_name,
            "text_cache": metrics["text_cache"],
        }
        _cleanup_old_sessions()

        return {
            "session_id": session_id,
            "project_name": display_name,
            "files": files_meta,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/scan-upload")
async def api_scan_upload(
    files: list[UploadFile] = File(...),
    rel_paths: str = Form("[]"),
):
    temp_dir = Path(tempfile.mkdtemp(prefix="fb_upload_"))
    try:
        parsed_paths: list[str] = json.loads(rel_paths) if rel_paths else []
        top_folders: set[str] = set()

        for idx, f in enumerate(files):
            raw_rel = parsed_paths[idx] if idx < len(parsed_paths) else (f.filename or f"file_{idx}")
            safe_rel = _safe_rel_path(raw_rel)
            if not safe_rel:
                continue

            data = await f.read()

            # Automatically extract uploaded .zip archives while preserving folder structure
            if len(files) == 1 and safe_rel.suffix.lower() == ".zip":
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    for member in zf.infolist():
                        if member.is_dir():
                            continue
                        member_rel = _safe_rel_path(member.filename)
                        if not member_rel:
                            continue
                        if len(member_rel.parts) > 1:
                            top_folders.add(member_rel.parts[0])
                        out_file = temp_dir / member_rel
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        out_file.write_bytes(zf.read(member))
                continue

            if len(safe_rel.parts) > 1:
                top_folders.add(safe_rel.parts[0])

            dest = temp_dir / safe_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

        # If all files share a single top-level folder (e.g., uploading "MyProject/..."), use it as root
        scan_root = temp_dir
        display_name = "Uploaded_Bundle"
        if len(top_folders) == 1:
            single_folder = next(iter(top_folders))
            candidate = temp_dir / single_folder
            if candidate.is_dir():
                scan_root = candidate
                display_name = single_folder

        metrics = scan_project_metrics(str(scan_root))
        if not metrics["valid_files"]:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise HTTPException(status_code=400, detail="No supported files were found in the uploaded folder or files.")

        session_id = temp_dir.name
        files_meta = []
        for fpath in metrics["valid_files"]:
            rel_path = fpath.relative_to(scan_root).as_posix()
            w, t = metrics["file_stats"][fpath]
            files_meta.append({
                "rel_path": rel_path,
                "words": w,
                "tokens": t,
                "is_ai": is_ai_essential_file(fpath, scan_root),
            })

        SESSIONS[session_id] = {
            "root_path": scan_root,
            "temp_dir": temp_dir,
            "display_name": display_name,
            "text_cache": metrics["text_cache"],
        }
        _cleanup_old_sessions()

        return {
            "session_id": session_id,
            "project_name": display_name,
            "files": files_meta,
        }
    except HTTPException:
        raise
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/render-session")
def api_render_session(
    session_id: str = Form(...),
    selected_paths: str = Form(...),
    output_format: str = Form("md"),
):
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired. Please reload the source in Step 1.")

    root_path: Path = session["root_path"]
    rel_list: list[str] = json.loads(selected_paths)
    target_files = [
        (root_path / rel).resolve()
        for rel in rel_list
        if (root_path / rel).resolve().is_file()
    ]

    if output_format == "tree":
        tree_str = generate_tree_from_files(
            root_path,
            target_files,
            display_root_name=session["display_name"],
        )
        flat_paths = "\n".join(p.relative_to(root_path).as_posix() for p in sorted(target_files))
        content = (
            f"# FOLDER & FILE PATH STRUCTURE: {session['display_name']}\n"
            f"# Selected Files: {len(target_files)}\n\n"
            f"## VISUAL TREE\n{tree_str}\n\n"
            f"## FLAT FILE PATHS\n{flat_paths}"
        )
        return {"content": content}

    if output_format == "chunks":
        chunks_json = build_rag_chunks_json(
            str(root_path),
            target_files,
            text_cache=session["text_cache"],
        )
        return {"content": chunks_json}

    if output_format == "zip":
        tree_str = generate_tree_from_files(
            root_path,
            target_files,
            display_root_name=session["display_name"],
        )
        return {
            "content": (
                f"Ready to download ZIP archive for '{session['display_name']}' "
                f"containing {len(target_files)} selected files:\n\n{tree_str}\n\n"
                "Click '📁 Download Project Folder (.zip)' below to save it."
            )
        }

    res = bundle_selected_files(
        str(root_path),
        target_files,
        mode_label="Selected Files",
        display_root_name=session["display_name"],
        text_cache=session["text_cache"],
    )
    return {"content": res["content"]}


@app.post("/api/download-session-zip")
def api_download_session_zip(session_id: str = Form(...), selected_paths: str = Form(...)):
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired. Please reload the source.")

    root_path: Path = session["root_path"]
    rel_list: list[str] = json.loads(selected_paths)
    folder_prefix = session["display_name"].replace("/", "_")

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in rel_list:
            fpath = (root_path / rel).resolve()
            if fpath.is_file() and root_path in fpath.parents:
                zf.write(fpath, arcname=f"{folder_prefix}/{rel}")

    return Response(
        content=zip_buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{folder_prefix}.zip"'},
    )


@app.post("/api/unbundle-zip")
def api_unbundle_zip(markdown_text: str = Form(...), project_name: str = Form("Reconstructed_Project")):
    pattern = re.compile(
        r"^###\s+`([^`]+)`\s*\r?\n```[^\r\n]*\r?\n(.*?)\r?\n```",
        re.MULTILINE | re.DOTALL,
    )
    matches = pattern.findall(markdown_text)
    if not matches:
        raise HTTPException(
            status_code=400,
            detail="No valid FileBundler file blocks (### `path/to/file` + code block) found.",
        )

    safe_root = re.sub(r"[^\w\-]+", "_", project_name).strip() or "Reconstructed_Project"
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel_str, code_body in matches:
            clean_rel = rel_str.strip().lstrip("/\\")
            if ".." in Path(clean_rel).parts:
                continue
            zf.writestr(f"{safe_root}/{clean_rel}", code_body + "\n")

    return Response(
        content=zip_buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_root}.zip"'},
    )


@app.post("/api/extract-video-url")
def api_extract_video_url(url: str = Form(...), model_size: str = Form("base")):
    try:
        return extract_from_video_url(url, model_size=model_size, include_timestamps=True)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/upload-video")
async def api_upload_video(file: UploadFile = File(...), model_size: str = Form("base")):
    temp_dir = Path(tempfile.mkdtemp(prefix="fb_vid_"))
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
    uvicorn.run(app, host="0.0.0.0", port=8000)