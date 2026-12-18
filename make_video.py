import os
import re
import json
import subprocess
import requests
from pathlib import Path

WORK = Path("work")
OUT = Path("output")
WORK.mkdir(exist_ok=True)
OUT.mkdir(exist_ok=True)

SEARCH_QUERY = os.environ.get("SEARCH_QUERY", "Aquaman obtains the trident scene").strip()
TARGET_SECONDS = int(os.environ.get("TARGET_SECONDS", "90"))
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
YT_COOKIES = os.environ.get("YT_COOKIES", "").strip()

COOKIE_FILE = WORK / "cookies.txt"
if YT_COOKIES:
    COOKIE_FILE.write_text(YT_COOKIES, encoding="utf-8")


def run(cmd):
    print(">>", " ".join(str(c) for c in cmd))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("STDOUT:", res.stdout[-1000:])
        print("STDERR:", res.stderr[-1000:])
        raise RuntimeError(f"Command failed: {' '.join(map(str, cmd))}")
    return res.stdout


def ytdlp_base():
    cmd = ["yt-dlp", "--no-warnings"]
    if YT_COOKIES and COOKIE_FILE.exists():
        cmd += ["--cookies", str(COOKIE_FILE)]
    return cmd


def search_youtube_clip(query):
    """Search top 5 YouTube clips and pick the first one between 1.5 and 15 minutes."""
    cmd = ytdlp_base() + [
        f"ytsearch5:{query} official clip",
        "--dump-json",
        "--flat-playlist",
    ]
    out = run(cmd)
    candidates = []
    for line in out.strip().splitlines():
        try:
            data = json.loads(line)
            dur = data.get("duration") or 0
            if 90 <= dur <= 900:
                candidates.append(data)
        except Exception:
            continue
    if not candidates:
        first = json.loads(out.strip().splitlines()[0])
        if "url" in first and str(first["url"]).startswith("http"):
            return first["url"]
        return f"https://www.youtube.com/watch?v={first['id']}"
    vid = candidates[0]
    return f"https://www.youtube.com/watch?v={vid['id']}"


def download_video_and_subs(url):
    """Download video (max 1080p mp4) and English auto/manual subtitles."""
    out_tmpl = str(WORK / "source.%(ext)s")
    cmd = ytdlp_base() + [
        "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b",
        "--merge-output-format", "mp4",
        "--write-subs", "--write-auto-subs",
        "--sub-lang", "en",
        "--sub-format", "srt/vtt",
        "-o", out_tmpl,
        url,
    ]
    run(cmd)
    video_path = WORK / "source.mp4"
    subs = list(WORK.glob("source*.srt")) + list(WORK.glob("source*.vtt"))
    sub_text = ""
    if subs:
        sub_text = parse_subs_compact(subs[0].read_text(encoding="utf-8", errors="ignore"))
    return video_path, sub_text


def parse_subs_compact(raw):
    """Clean VTT/SRT into concise timestamped lines for the LLM."""
    lines = raw.splitlines()
    out = []
    cur_ts = ""
    for line in lines:
        line = line.strip()
        if not line or line.startswith("WEBVTT") or line.isdigit():
            continue
        if "-->" in line:
            cur_ts = line.split("-->")[0].strip().split(".")[0].replace(",", ".")
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and (not out or clean not in out[-1]):
            out.append(f"[{cur_ts}] {clean}")
    return "\n".join(out[:250])


def get_duration(path):
    out = run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ])
    return float(out.strip())


def ts_to_sec(ts):
    parts = ts.strip().replace(",", ".").split(":")
    parts = [float(p) for p in parts]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def pick_clips_with_groq(sub_text, total_dur):
    """Use Groq free LLM (Llama 3.3 70B) to select dramatic dialogue cuts + viral metadata."""
    if not GROQ_API_KEY:
        raise RuntimeError("Missing GROQ_API_KEY secret!")

    prompt = f"""You are a viral movie-edit strategist (like @seth.movie8 on YouTube).
Topic: {SEARCH_QUERY}
Source video duration: {int(total_dur)} seconds.
Target final edit length: around {TARGET_SECONDS} seconds.

Transcript:
{sub_text[:12000] if sub_text else "No transcript available. Pick well-paced segments evenly across the video."}

Return ONLY valid JSON with this exact schema:
{{
  "title": "Catchy POV hook title under 80 chars #movie #edit #film #shorts",
  "description": "2-line engaging hook + Fair Use Disclaimer under Section 107 of the Copyright Act 1976.",
  "tags": ["movie", "edit", "film", "shorts", "movieedit"],
  "clips": [
    {{"start": "00:00:10", "end": "00:00:25"}}
  ]
}}
Rules:
- Clips must be chronological, non-overlapping, dramatic, and within 0 to {int(total_dur)} seconds.
- Total duration of clips should be close to {TARGET_SECONDS} seconds (between 45 and 160 seconds).
- Output pure JSON only, no markdown fences."""

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": "llama-3.3-70b-versatile",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def cut_and_concat(video_path, clips, total_dur):
    seg_files = []
    for i, c in enumerate(clips):
        start = max(0.0, ts_to_sec(c["start"]))
        end = min(total_dur, ts_to_sec(c["end"]))
        if end - start < 2:
            continue
        seg = WORK / f"seg_{i:02d}.mp4"
        run([
            "ffmpeg", "-y",
            "-ss", f"{start:.2f}",
            "-to", f"{end:.2f}",
            "-i", str(video_path),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(seg),
        ])
        seg_files.append(seg)

    if not seg_files:
        seg = WORK / "seg_00.mp4"
        run([
            "ffmpeg", "-y", "-ss", "0", "-t", str(min(TARGET_SECONDS, int(total_dur))),
            "-i", str(video_path),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(seg),
        ])
        seg_files = [seg]

    concat_list = WORK / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{f.resolve()}'" for f in seg_files),
        encoding="utf-8",
    )
    joined = WORK / "joined.mp4"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list), "-c", "copy", str(joined),
    ])
    return joined


def generate_ass_subtitles(video_path):
    """Extract audio -> Groq Whisper word timestamps -> styled .ass subtitles."""
    audio_mp3 = WORK / "audio.mp3"
    run([
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k",
        str(audio_mp3),
    ])

    with open(audio_mp3, "rb") as f:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": ("audio.mp3", f, "audio/mpeg")},
            data={
                "model": "whisper-large-v3-turbo",
                "response_format": "verbose_json",
                "timestamp_granularities[]": "word",
            },
            timeout=120,
        )
    resp.raise_for_status()
    data = resp.json()
    words = data.get("words") or []

    def fmt_ass_time(sec):
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        cs = int(round((sec - int(sec)) * 100))
        if cs >= 100:
            cs = 99
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,64,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,5,2,2,60,60,340,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    chunk_size = 3
    for i in range(0, len(words), chunk_size):
        chunk = words[i:i + chunk_size]
        start = chunk[0]["start"]
        end = max(chunk[-1]["end"], start + 0.35)
        text = " ".join(w["word"].strip() for w in chunk).upper()
        text = text.replace("{", "").replace("}", "")
        events.append(f"Dialogue: 0,{fmt_ass_time(start)},{fmt_ass_time(end)},Default,,0,0,0,,{text}")

    ass_path = WORK / "subs.ass"
    ass_path.write_text(header + "\n".join(events), encoding="utf-8")
    return ass_path


def render_vertical_short(joined_path, ass_path):
    """9:16 blurred background + sharp foreground + eq/unsharp + burned subtitles + optional BG music."""
    final_path = OUT / "final_short.mp4"
    ass_escaped = str(ass_path.resolve()).replace(":", "\\:")

    bg_music = Path("assets/bg_music.mp3")
    vf = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=25:5,eq=brightness=-0.12[bg_out];"
        "[fg]scale=1080:-2,eq=contrast=1.08:saturation=1.15,unsharp=5:5:0.6[fg_out];"
        f"[bg_out][fg_out]overlay=(W-w)/2:(H-h)/2,subtitles='{ass_escaped}'[v]"
    )

    if bg_music.exists():
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-stream_loop", "-1", "-i", str(bg_music),
            "-filter_complex",
            f"{vf};[0:a]volume=1.0[a0];[1:a]volume=0.14[a1];[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-c:a", "aac", "-b:a", "128k",
            "-shortest", str(final_path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-filter_complex", vf,
            "-map", "[v]", "-map", "0:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-c:a", "aac", "-b:a", "128k",
            str(final_path),
        ]
    run(cmd)
    return final_path


def upload_to_youtube(video_path, meta):
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("YouTube secrets not set — skipping auto-upload (video saved as artifact).")
        return None

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": meta["title"][:95],
            "description": meta["description"],
            "tags": meta.get("tags", ["movie", "edit", "shorts"]),
            "categoryId": "1",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    vid_id = resp["id"]
    return f"https://youtube.com/shorts/{vid_id}"


def notify_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=15,
        )
    except Exception as e:
        print("Telegram notify failed:", e)


def main():
    print(f"Searching YouTube for: {SEARCH_QUERY}")
    url = search_youtube_clip(SEARCH_QUERY)
    print("Picked URL:", url)

    video_path, sub_text = download_video_and_subs(url)
    total_dur = get_duration(video_path)
    print(f"Downloaded source video ({total_dur:.1f}s)")

    meta = pick_clips_with_groq(sub_text, total_dur)
    print("Selected clips & metadata:", json.dumps(meta, indent=2))

    joined_path = cut_and_concat(video_path, meta.get("clips", []), total_dur)
    ass_path = generate_ass_subtitles(joined_path)
    final_path = render_vertical_short(joined_path, ass_path)
    print("Final video ready:", final_path)

    yt_link = upload_to_youtube(final_path, meta)
    msg = f"Video Ready!\nTitle: {meta['title']}"
    if yt_link:
        msg += f"\nYouTube (Private): {yt_link}"
    else:
        msg += "\nSaved in GitHub Actions Artifacts (download & review)."
    notify_telegram(msg)
    print(msg)


if __name__ == "__main__":
    main()
