"""
reddit_video_ideas.py

Scrapes top posts from AI subreddits, uses Claude to generate ranked YouTube
video ideas, and emails a daily digest via Zoho SMTP.
"""

import os
import ssl
import smtplib
import time
from datetime import date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import anthropic
import requests

# ── Config ─────────────────────────────────────────────────────────────────

SUBREDDITS = ["ClaudeAI", "ChatGPT", "artificial", "AITools"]
MIN_SCORE = 50
MIN_COMMENTS = 10
POSTS_PER_SUB = 25

REDDIT_HEADERS = {
    "User-Agent": "python:youtube-research:v1.0 (by /u/gusjneill)"
}

ZOHO_SMTP_SERVER = "smtp.zoho.com.au"
ZOHO_SMTP_PORT = 465
TO_EMAIL = "gus.j.neill@gmail.com"

# ── Reddit scraping ─────────────────────────────────────────────────────────

def fetch_posts(subreddit: str, sort: str = "top") -> list[dict]:
    url = f"https://www.reddit.com/r/{subreddit}/{sort}.json"
    params = {"t": "day", "limit": POSTS_PER_SUB}
    try:
        resp = requests.get(url, headers=REDDIT_HEADERS, params=params, timeout=15)
        resp.raise_for_status()
        children = resp.json()["data"]["children"]
        posts = []
        for child in children:
            d = child["data"]
            posts.append({
                "id": d["id"],
                "subreddit": subreddit,
                "title": d["title"],
                "score": d["score"],
                "num_comments": d["num_comments"],
                "url": f"https://www.reddit.com{d['permalink']}",
                "selftext": (d.get("selftext") or "")[:300],
            })
        return posts
    except Exception as e:
        print(f"  [warn] r/{subreddit} {sort}: {e}")
        return []


def get_top_comment(post_url: str) -> str:
    try:
        json_url = post_url.rstrip("/") + ".json?limit=1&sort=top"
        resp = requests.get(json_url, headers=REDDIT_HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        comments = data[1]["data"]["children"]
        for c in comments:
            if c["kind"] == "t1":
                return (c["data"].get("body") or "")[:200]
        return ""
    except Exception:
        return ""


def scrape_reddit() -> list[dict]:
    seen_ids: set[str] = set()
    all_posts: list[dict] = []

    for sub in SUBREDDITS:
        for sort in ["top", "hot"]:
            posts = fetch_posts(sub, sort)
            time.sleep(1)
            for p in posts:
                if p["id"] in seen_ids:
                    continue
                if p["score"] >= MIN_SCORE or p["num_comments"] >= MIN_COMMENTS:
                    seen_ids.add(p["id"])
                    all_posts.append(p)

    # Fetch top comment for each qualifying post
    for p in all_posts:
        p["top_comment"] = get_top_comment(p["url"])
        time.sleep(0.5)

    return all_posts


# ── Claude idea generation ──────────────────────────────────────────────────

PROMPT_TEMPLATE = """\
You are a YouTube content strategist specialising in AI tools and technology.

Below is a list of trending Reddit posts from AI communities today. Your job is to identify the 5 best YouTube video ideas from these posts.

For each idea output:
- A punchy, search-friendly YouTube title (max 70 chars)
- Search potential: HIGH / MEDIUM / LOW — with one sentence of reasoning
- Angle: what makes this video worth watching (1-2 sentences)
- Hook: the opening line or visual for the first 10 seconds

Prioritise posts where:
- The question has no clear, definitive YouTube answer yet
- The topic confuses newcomers or experts disagree
- There is emotional charge in the comments (frustration, excitement, controversy)
- It touches a pain point every Claude/ChatGPT user has experienced

Output format — use this exactly, one idea per numbered block:

1. TITLE: ...
   SEARCH: HIGH — [reason]
   ANGLE: ...
   HOOK: ...

2. TITLE: ...
   ...

--- POSTS ---

{posts_block}
"""


def format_posts_block(posts: list[dict]) -> str:
    lines = []
    for i, p in enumerate(posts, 1):
        lines.append(
            f"{i}. [{p['subreddit']}] {p['title']}\n"
            f"   Score: {p['score']} | Comments: {p['num_comments']}\n"
            f"   URL: {p['url']}\n"
            f"   Body: {p['selftext'][:200] if p['selftext'] else '(link post)'}\n"
            f"   Top comment: {p['top_comment'][:200] if p['top_comment'] else '(none)'}"
        )
    return "\n\n".join(lines)


def generate_ideas(posts: list[dict]) -> str:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")

    client = anthropic.Anthropic(api_key=api_key)
    posts_block = format_posts_block(posts)
    prompt = PROMPT_TEMPLATE.format(posts_block=posts_block)

    msg = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text


# ── Email sending ───────────────────────────────────────────────────────────

def build_email(ideas_text: str, post_count: int, sub_count: int) -> MIMEMultipart:
    zoho_email = os.environ.get("ZOHO_EMAIL", "gus.neill@tryairesidency.com")
    today = date.today().strftime("%-d %b %Y")

    subject = f"YouTube ideas — {today} ({post_count} posts reviewed)"

    divider = "━" * 40

    plain = (
        f"Reviewed {post_count} posts across {sub_count} subreddits. 5 ideas below.\n\n"
        f"{divider}\n\n"
        f"{ideas_text}\n\n"
        f"{divider}\n"
        f"Subreddits: {', '.join('r/' + s for s in SUBREDDITS)}"
    )

    ideas_html = ideas_text.replace("\n", "<br>")
    subs_html = ", ".join(f"r/{s}" for s in SUBREDDITS)
    html = f"""\
<html><body style="font-family:system-ui,sans-serif;max-width:700px;margin:auto;color:#1f2937;">
  <p>Reviewed <strong>{post_count}</strong> posts across {sub_count} subreddits. 5 ideas below.</p>
  <hr style="border:1px solid #e5e7eb;">
  <pre style="white-space:pre-wrap;font-family:system-ui,sans-serif;font-size:14px;line-height:1.6;">{ideas_html}</pre>
  <hr style="border:1px solid #e5e7eb;">
  <p style="color:#6b7280;font-size:12px;">Subreddits: {subs_html}</p>
</body></html>"""

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = zoho_email
    msg["To"] = TO_EMAIL
    msg.attach(MIMEText(plain, "plain"))
    msg.attach(MIMEText(html, "html"))
    return msg


def send_email(msg: MIMEMultipart) -> None:
    zoho_email = os.environ.get("ZOHO_EMAIL")
    zoho_password = os.environ.get("ZOHO_PASSWORD")
    if not zoho_email or not zoho_password:
        raise RuntimeError("ZOHO_EMAIL or ZOHO_PASSWORD not set")

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(ZOHO_SMTP_SERVER, ZOHO_SMTP_PORT, context=context) as server:
        server.login(zoho_email, zoho_password)
        server.sendmail(zoho_email, TO_EMAIL, msg.as_string())
    print(f"Email sent to {TO_EMAIL}")


def send_error_email(error: str) -> None:
    zoho_email = os.environ.get("ZOHO_EMAIL")
    zoho_password = os.environ.get("ZOHO_PASSWORD")
    if not zoho_email or not zoho_password:
        return

    today = date.today().strftime("%-d %b %Y")
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"YouTube ideas — {today} — ERROR"
    msg["From"] = zoho_email
    msg["To"] = TO_EMAIL
    msg.attach(MIMEText(f"Script failed:\n\n{error}", "plain"))

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(ZOHO_SMTP_SERVER, ZOHO_SMTP_PORT, context=context) as server:
            server.login(zoho_email, zoho_password)
            server.sendmail(zoho_email, TO_EMAIL, msg.as_string())
    except Exception:
        pass


# ── Main ────────────────────────────────────────────────────────────────────

def main() -> None:
    try:
        print("Scraping Reddit...")
        posts = scrape_reddit()
        print(f"  {len(posts)} qualifying posts found")

        if not posts:
            raise RuntimeError("No posts met the engagement threshold — check subreddit list or thresholds")

        print("Generating ideas with Claude...")
        ideas_text = generate_ideas(posts)

        print("Sending email...")
        msg = build_email(ideas_text, len(posts), len(SUBREDDITS))
        send_email(msg)

    except Exception as e:
        import traceback
        err = traceback.format_exc()
        print(f"ERROR: {e}\n{err}")
        send_error_email(err)
        raise


if __name__ == "__main__":
    main()
