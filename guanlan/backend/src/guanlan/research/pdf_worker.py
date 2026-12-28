"""只通过标准流解析单个 PDF。未解析页显式标记，不执行附件、链接或脚本。"""

import io
import json
import sys


def extract(payload: bytes) -> dict:
    """逐页保留原文并限制提取总量，超限交由人工处理。"""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    reader = PdfReader(io.BytesIO(payload))
    count = len(reader.pages)
    if not 1 <= count <= 800:
        raise ValueError("page_limit")
    pages = []
    length = 0
    for page in reader.pages:
        try:
            text = page.extract_text().replace("\x00", "").strip()
        except (PdfReadError, ValueError, TypeError, KeyError, IndexError):
            text = ""
        length += len(text)
        if length > 2_000_000:
            raise ValueError("text_limit")
        pages.append(text)
    return {"pages": pages}


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    sys.stdout.buffer.write(
        json.dumps(extract(sys.stdin.buffer.read()), ensure_ascii=False).encode(
            "utf-8", "replace"
        )
    )
