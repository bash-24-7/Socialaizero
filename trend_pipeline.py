import json
from pathlib import Path

from collectors.trend_collector import collect_all
from ai.content_writer import generate_content, save_content

BASE_DIR = Path.home() / "SocialAI-Zero"
TREND_FILE = BASE_DIR / "output" / "trends" / "latest_trends.json"


def load_trends():
    if not TREND_FILE.exists():
        raise FileNotFoundError("No trend file found.")

    data = json.loads(TREND_FILE.read_text(encoding="utf-8"))
    return data.get("posts", [])


def main():
    print("\n================================")
    print("       SOCIALAI ZERO")
    print("    TREND TO CONTENT PIPELINE")
    print("================================")
    print("\nWARNING: This legacy Reddit path bypasses research, evidence")
    print("verification and the approval gate. Treat output as an")
    print("unverified draft. Use pipeline_orchestrator.py for verified content.")

    print("\nCollecting fresh Reddit posts...")
    collect_all()

    posts = load_trends()

    if not posts:
        print("\nNo posts were collected.")
        print("Check your internet connection or Reddit feed access.")
        return

    # Show up to 10 collected posts.
    choices = posts[:10]

    print("\nAVAILABLE TOPICS")
    print("================")

    for number, post in enumerate(choices, start=1):
        print(f"\n{number}. {post['topic']}")
        print(f"   Source: {post['source']}")
        print(f"   Link: {post['url']}")

    print("\n0. Exit")

    try:
        selected = int(input("\nChoose a topic number: ").strip())
    except ValueError:
        print("Please enter a valid number.")
        return

    if selected == 0:
        print("No content generated.")
        return

    if selected < 1 or selected > len(choices):
        print("Invalid selection.")
        return

    post = choices[selected - 1]

    topic = post["topic"]

    context = f"""
SOURCE: {post['source']}
SOURCE RANK IN FEED: {post['source_rank']}
PUBLISHED: {post.get('published', 'Not provided')}
SOURCE LINK: {post['url']}
AVAILABLE SUMMARY: {post.get('summary', '')}

IMPORTANT:
This is one post from a Reddit hot RSS feed.
Its position is not proof of popularity across social media.
Do not claim it is viral or trending everywhere.
Use only facts supported by the supplied title and summary.
If the information is insufficient, keep the caption general.
Do not invent events, statistics, people, or communities.
"""

    print("\nSelected topic:")
    print(topic)

    try:
        content = generate_content(topic, context)

        print("\n================================")
        print("GENERATED CONTENT")
        print("================================\n")
        print(content)

        filename = save_content(topic, content)

        print("\nSource:", post["url"])
        print("Saved:", filename)
        print("\nReview the content before publishing.")

    except Exception as error:
        print("\nPipeline error:", error)


if __name__ == "__main__":
    main()
