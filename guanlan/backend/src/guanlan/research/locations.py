"""从已授权的同页 PDF 文本恢复提示性位置，不根据财务含义补猜列。"""

import re

SECTION = re.compile(
    r"^(?:第[一二三四五六七八九十百零〇0-9]+(?:[章节節篇]|部分)|[一二三四五六七八九十]+、|(?:chapter|section)\s+\d+\b)",
    re.IGNORECASE,
)
UNIT = re.compile(r"^(?:金额)?[单單]位\s*[:：]\s*(.{1,32})$")


def restore(blocks):
    """按块号还原单页文本。块不连续或重叠不一致则不提供位置。"""
    parts = []
    for i, block in enumerate(blocks, 1):
        text = block["passage"]
        if block["part"] != i or (
            parts
            and (
                len(parts[-1]) != (800 if i == 2 else 720)
                or parts[-1][-80:] != text[:80]
            )
        ):
            return None
        parts.append(text if i == 1 else text[80:])
    return "".join(parts)


def cells(line):
    """仅接收明确的制表符、竖线或连续空格分隔，保留空单元的列号。"""
    text = line.strip(" ")
    if "|" in text:
        return "|", text.removeprefix("|").removesuffix("|").split("|")
    if "\t" in text:
        return "\t", text.split("\t")
    return " ", re.split(" {2,}", text)


def locate(page, part, passage, term):
    """返回块内首次字面命中所在的提取文本行。按引用回看时定位块首。"""
    if not page:
        return None
    hit = re.search(re.escape(term), passage, re.IGNORECASE)
    if not hit:
        return None
    offset = (part - 1) * 720 + hit.start()
    index = page.count("\n", 0, offset)
    lines = page.split("\n")
    out = {"line": index + 1}
    for line in reversed(lines[: index + 1]):
        text = line.strip()
        if len(text) > 90:
            continue
        if SECTION.match(text):
            out["section"] = text
            break
        if "unit" not in out and (unit := UNIT.fullmatch(text)):
            out["unit"] = unit[1]
    if not term or "\n" in term:
        return out
    sep, row = cells(lines[index])
    if not 2 <= len(row) <= 32:
        return out
    # 要求整组表格行列数相同，且有文本表头，禁止跨空行或跨页拼接。
    start = index
    for direction in (-1, 1):
        i = index + direction
        while 0 <= i < len(lines):
            delim, fields = cells(lines[i])
            if len(fields) < 2 or delim != sep:
                break
            if len(fields) != len(row):
                return out
            start = min(start, i)
            i += direction
    header = cells(lines[start])[1]
    if start == index or not re.search(r"[A-Za-z\u4e00-\u9fff]", header[0]):
        return out
    matches = [i for i, item in enumerate(row) if term.casefold() in item.casefold()]
    if len(matches) == 1:
        j = matches[0]
        label = header[j].strip()
        if label and len(label) <= 60 and len(row[0]) <= 80:
            out.update(
                column=j + 1, header=label, row=row[0].strip(), header_line=start + 1
            )
    return out


def annotate(db, symbol, rows, term):
    """只取已通过搜索过滤的版本与页，每页重建一次，不回传额外页面原文。"""
    pages = {}
    for r in rows:
        pages.setdefault((r["id"], r["page_no"]), []).append(r)
    for (version, page_no), hits in pages.items():
        blocks = db.execute(
            """SELECT p.part,p.passage FROM pdf_passage p
            JOIN pdf_version v USING(digest) WHERE v.symbol=%s AND v.id=%s AND p.page_no=%s
            ORDER BY p.part""",
            (symbol, version, page_no),
        )
        page = restore(blocks)
        for hit in hits:
            hit["location"] = locate(page, hit["part"], hit["passage"], term)
