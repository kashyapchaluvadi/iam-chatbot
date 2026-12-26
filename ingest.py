import re
import sys
from pathlib import Path

import chromadb

SOURCES = [
    {
        "name": "Microsoft Entra ID",
        "path": "docs_src/entra-docs/docs/identity",
        "url_base": "https://learn.microsoft.com/en-us/entra/identity",
    },
    {
        "name": "Active Directory (AD DS)",
        "path": "docs_src/windowsserverdocs/WindowsServerDocs/identity/ad-ds",
        "url_base": "https://learn.microsoft.com/en-us/windows-server/identity/ad-ds",
    },
]

DB_DIR = "chroma_db"
COLLECTION = "iam_docs"
MAX_CHUNK_CHARS = 1500
MIN_FILE_CHARS = 200
SKIP_DIRS = {"media", "includes", "images"}


def split_front_matter(text: str):
    title = ""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, flags=re.S)
    if m:
        t = re.search(r"^title:\s*(.+)$", m.group(1), flags=re.M)
        if t:
            title = t.group(1).strip().strip("'\"")
        text = text[m.end():]
    return title, text


def chunk_markdown(body: str):
    sections = re.split(r"\n(?=#{1,3} )", body)
    for section in sections:
        section = section.strip()
        if len(section) < 80:
            continue
        if len(section) <= MAX_CHUNK_CHARS:
            yield section
            continue
        current = ""
        for para in section.split("\n\n"):
            if len(current) + len(para) + 2 > MAX_CHUNK_CHARS and current:
                yield current.strip()
                current = ""
            current += para + "\n\n"
        if current.strip():
            yield current.strip()


def main():
    client = chromadb.PersistentClient(path=DB_DIR)
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    collection = client.create_collection(COLLECTION)

    total_chunks = 0
    for src in SOURCES:
        root = Path(src["path"])
        if not root.exists():
            print(f"[skip] Folder not found: {root}  (did you run the git clone steps?)")
            continue

        files = [
            p for p in root.rglob("*.md")
            if not (set(p.relative_to(root).parts) & SKIP_DIRS)
        ]
        print(f"{src['name']}: found {len(files)} markdown files")

        ids, docs, metas = [], [], []
        for i, path in enumerate(files, 1):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if len(text) < MIN_FILE_CHARS:
                continue
            title, body = split_front_matter(text)
            rel = path.relative_to(root).with_suffix("")
            url = f"{src['url_base']}/{rel.as_posix()}"
            if url.endswith("/index"):
                url = url[: -len("/index")]

            for n, chunk in enumerate(chunk_markdown(body)):
                ids.append(f"{src['name']}|{rel.as_posix()}|{n}")
                docs.append(chunk)
                metas.append({"title": title or rel.name, "url": url, "product": src["name"]})

            if len(ids) >= 300:
                collection.upsert(ids=ids, documents=docs, metadatas=metas)
                total_chunks += len(ids)
                ids, docs, metas = [], [], []
                print(f"  ...processed {i}/{len(files)} files ({total_chunks} chunks)", end="\r")

        if ids:
            collection.upsert(ids=ids, documents=docs, metadatas=metas)
            total_chunks += len(ids)
        print(f"\n  done: {src['name']}")

    print(f"\nFinished. {total_chunks} chunks stored in ./{DB_DIR}")
    if total_chunks == 0:
        print("Nothing was ingested. Check the folder paths in SOURCES at the top of ingest.py.")
        sys.exit(1)


if __name__ == "__main__":
    main()