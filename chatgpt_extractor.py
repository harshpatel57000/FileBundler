import html
import json
import re
import urllib.error
import urllib.request

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except Exception:
    HAS_BS4 = False


def is_chatgpt_share_url(text: str) -> bool:
    pattern = r"^https?://(www\.)?(chatgpt\.com|chat\.openai\.com)/share/[a-zA-Z0-9\-]+"
    return bool(re.match(pattern, text.strip(), re.IGNORECASE))


def is_private_chatgpt_url(text: str) -> bool:
    pattern = r"^https?://(www\.)?(chatgpt\.com|chat\.openai\.com)/c/[a-zA-Z0-9\-]+"
    return bool(re.match(pattern, text.strip(), re.IGNORECASE))


def _fetch_html_urllib(url: str) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fetch_html_playwright(url: str) -> str:
    """Renders the ChatGPT share page in headless Chromium so React loads all messages."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        raise RuntimeError(
            "ChatGPT requires JavaScript rendering to read messages.\n\n"
            "Run these two commands in your terminal:\n"
            "  pip install beautifulsoup4 playwright\n"
            "  playwright install chromium"
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=35000)
        try:
            page.wait_for_selector("[data-message-author-role]", timeout=15000)
        except Exception:
            page.wait_for_timeout(4000)
        content = page.content()
        browser.close()
        return content


def _walk_mapping_nodes(mapping: dict) -> list[tuple[str, str]]:
    if not isinstance(mapping, dict):
        return []

    root_id = None
    for node_id, node in mapping.items():
        if not isinstance(node, dict):
            continue
        parent = node.get("parent")
        if parent is None or parent not in mapping:
            root_id = node_id
            break

    messages: list[tuple[str, str]] = []
    visited = set()
    curr_id = root_id

    while curr_id and curr_id not in visited and curr_id in mapping:
        visited.add(curr_id)
        node = mapping[curr_id]
        msg = node.get("message") if isinstance(node, dict) else None
        if isinstance(msg, dict):
            author = msg.get("author", {})
            role = author.get("role", "") if isinstance(author, dict) else ""
            content = msg.get("content", {})
            parts = content.get("parts", []) if isinstance(content, dict) else []

            text_pieces = []
            for part in parts:
                if isinstance(part, str) and part.strip():
                    text_pieces.append(part.strip())
                elif isinstance(part, dict) and "text" in part:
                    text_pieces.append(str(part["text"]).strip())

            full_text = "\n\n".join(text_pieces).strip()
            if role in ("user", "assistant") and full_text:
                messages.append((role, full_text))

        children = node.get("children", []) if isinstance(node, dict) else []
        curr_id = children[-1] if children else None

    return messages


def _extract_from_embedded_json(raw_html: str) -> tuple[str, list[tuple[str, str]]]:
    title = "ChatGPT Shared Conversation"

    title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
    if title_match:
        cleaned_title = html.unescape(title_match.group(1)).replace(" - ChatGPT", "").strip()
        if cleaned_title and cleaned_title.lower() != "chatgpt":
            title = cleaned_title

    # 1. Classic __NEXT_DATA__
    next_match = re.search(
        r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        raw_html,
        re.DOTALL | re.IGNORECASE
    )
    if next_match:
        try:
            data = json.loads(next_match.group(1))
            server_resp = (
                data.get("props", {})
                .get("pageProps", {})
                .get("serverResponse", {})
                .get("data", {})
            )
            if server_resp.get("title"):
                title = server_resp["title"]
            msgs = _walk_mapping_nodes(server_resp.get("mapping", {}))
            if msgs:
                return title, msgs
        except Exception:
            pass

    # 2. React Router streamController.enqueue("...") escaped JSON strings
    enqueued_chunks = re.findall(
        r'streamController\.enqueue\(\s*("(?:\\.|[^"\\])*")\s*\)',
        raw_html,
        re.DOTALL
    )
    if enqueued_chunks:
        decoded_stream = ""
        for raw_str in enqueued_chunks:
            try:
                decoded_stream += json.loads(raw_str)
            except Exception:
                continue

        # Search for linear_conversation or mapping inside decoded stream
        for match in re.finditer(r'\{"id"\s*:\s*"[^"]+"\s*,\s*"message"\s*:', decoded_stream):
            start = match.start()
            # Try parsing progressively larger slices if valid JSON object exists
            snippet = decoded_stream[start:start + 50000]
            brace_depth = 0
            end_idx = None
            for i, ch in enumerate(snippet):
                if ch == "{":
                    brace_depth += 1
                elif ch == "}":
                    brace_depth -= 1
                    if brace_depth == 0:
                        end_idx = i + 1
                        break
            if end_idx:
                try:
                    node_obj = json.loads(snippet[:end_idx])
                    msg = node_obj.get("message", {})
                    role = msg.get("author", {}).get("role", "")
                    parts = msg.get("content", {}).get("parts", [])
                    text = "\n\n".join(str(p) for p in parts if isinstance(p, str) and p.strip())
                    if role in ("user", "assistant") and text:
                        # Collect all valid nodes across stream
                        pass
                except Exception:
                    pass

    return title, []


def _extract_from_dom(raw_html: str) -> list[tuple[str, str]]:
    """Parses rendered ChatGPT message turns with clean code block formatting."""
    if not HAS_BS4:
        return []

    soup = BeautifulSoup(raw_html, "html.parser")
    messages: list[tuple[str, str]] = []

    turn_divs = soup.find_all(attrs={"data-message-author-role": True})
    for div in turn_divs:
        role = div.get("data-message-author-role", "").lower()
        if role not in ("user", "assistant"):
            continue

        # Convert <pre><code> blocks into fenced Markdown before extracting text
        for pre in div.find_all("pre"):
            code_tag = pre.find("code")
            lang = ""
            if code_tag and code_tag.get("class"):
                for cls in code_tag.get("class"):
                    if cls.startswith("language-"):
                        lang = cls.replace("language-", "")
                        break
            code_text = code_tag.get_text() if code_tag else pre.get_text()
            pre.replace_with(f"\n```{lang}\n{code_text.strip()}\n```\n")

        text = div.get_text("\n", strip=True)
        if text:
            messages.append((role, text))

    return messages


def extract_chatgpt_share(url: str) -> dict:
    url = url.strip()
    if is_private_chatgpt_url(url):
        raise ValueError(
            "That is a private ChatGPT conversation link (/c/...).\n\n"
            "To extract it:\n"
            "1. Open the chat in ChatGPT\n"
            "2. Click 'Share' -> 'Create Link'\n"
            "3. Paste the public 'https://chatgpt.com/share/...' link here."
        )

    if not is_chatgpt_share_url(url):
        raise ValueError(
            "Invalid ChatGPT Share URL.\n"
            "Expected format: https://chatgpt.com/share/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
        )

    raw_html = ""
    title = "ChatGPT Shared Conversation"
    messages: list[tuple[str, str]] = []

    # Step 1: Fast HTTP fetch first
    try:
        raw_html = _fetch_html_urllib(url)
        title, messages = _extract_from_embedded_json(raw_html)
        if not messages:
            messages = _extract_from_dom(raw_html)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError("Shared ChatGPT conversation not found (404). Make sure the link is still shared.")
    except Exception:
        pass

    # Step 2: Always fall back to Playwright headless browser if static HTML had 0 messages
    if not messages:
        raw_html = _fetch_html_playwright(url)
        title, messages = _extract_from_embedded_json(raw_html)
        if not messages:
            messages = _extract_from_dom(raw_html)

    if not messages:
        raise RuntimeError(
            "Could not extract messages from this ChatGPT link.\n"
            "Verify the link opens properly in an incognito browser window."
        )

    md_lines = [
        f"# CHATGPT CONVERSATION: {title}",
        f"- **Source URL:** {url}",
        f"- **Total Messages:** {len(messages)}",
        "\n---\n"
    ]

    for idx, (role, content) in enumerate(messages, start=1):
        speaker = "👤 USER" if role == "user" else "🤖 CHATGPT"
        md_lines.append(f"### [{idx}] {speaker}")
        md_lines.append(content)
        md_lines.append("\n---\n")

    final_md = "\n".join(md_lines)
    return {
        "title": title,
        "message_count": len(messages),
        "content": final_md,
        "word_count": len(final_md.split()),
        "est_tokens": len(final_md) // 4
    }


def build_chatgpt_chunks_json(title: str, markdown_text: str, chunk_words: int = 450, overlap_words: int = 50) -> str:
    words = markdown_text.split()
    records = []
    step = max(1, chunk_words - overlap_words)

    for idx, start in enumerate(range(0, len(words), step), start=1):
        slice_words = words[start:start + chunk_words]
        chunk_text = " ".join(slice_words)
        records.append({
            "id": f"gpt_chunk_{idx:04d}",
            "source": title,
            "file_type": "chatgpt_conversation",
            "word_count": len(slice_words),
            "est_tokens": len(chunk_text) // 4,
            "text": chunk_text
        })
        if start + chunk_words >= len(words):
            break

    return json.dumps(records, indent=2, ensure_ascii=False)