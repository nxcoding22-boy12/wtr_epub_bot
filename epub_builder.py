import os
import re
from typing import Iterable, Tuple
from ebooklib import epub


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]+', "", name).strip()
    return cleaned[:80] or "wtr_lab_novel"


def build_epub(
    novel_title: str,
    chapters: Iterable[Tuple[int, str, str]],
    output_dir: str = "exports",
    author: str = "WTR-Lab",
) -> str:
    """
    chapters: iterable of (chapter_index, chapter_title, content_html)
    Returns path to generated .epub file.
    """
    os.makedirs(output_dir, exist_ok=True)
    book = epub.EpubBook()
    book.set_identifier(f"wtr-{sanitize_filename(novel_title).lower().replace(' ', '-')}")
    book.set_title(novel_title)
    book.set_language("en")
    book.add_author(author)

    epub_chapters = []
    toc = []

    for idx, ch_title, ch_html in chapters:
        filename = f"chap_{idx:04d}.xhtml"
        item = epub.EpubHtml(title=ch_title, file_name=filename, lang="en")
        item.content = (
            f"<html><head><title>{ch_title}</title></head>"
            f"<body><h2>{ch_title}</h2>{ch_html}</body></html>"
        )
        book.add_item(item)
        epub_chapters.append(item)
        toc.append(epub.Link(filename, ch_title, f"chap_{idx:04d}"))

    book.toc = tuple(toc)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + epub_chapters

    out_path = os.path.join(output_dir, f"{sanitize_filename(novel_title)}.epub")
    epub.write_epub(out_path, book)
    return out_path
  
