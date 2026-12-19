"""检查仓库文档的阅读预算、相对链接和专题入口，只输出提示，不阻止提交。"""

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> str:
    """在仓库根目录执行只读 Git 命令，失败时保留原始错误。"""
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def links(path: Path, content: str) -> set[Path]:
    """解析正文中的 Markdown 行内相对链接，跳过示例代码和外部网址。"""
    targets = set()
    fence = None
    for number, line in enumerate(content.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            marker = line.lstrip()[:3]
            fence = None if fence == marker else fence or marker
            continue
        if fence:
            continue
        for raw in re.findall(r'\]\(([^)\s]+)\)', re.sub(r'`[^`]*`', '', line)):
            url = urlsplit(raw)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (path.parent / unquote(url.path)).resolve()
            targets.add(target)
            if not target.exists():
                print(f"链接失效 {path.relative_to(ROOT)}:{number} → {raw}")
    return targets


def main() -> None:
    """统计工作树相对 HEAD 的字符增减，检查模块专题是否由对应入口直接引用。"""
    files = git("ls-files", "-co", "--exclude-standard", "-z", "--", "*.md")
    tracked = set(git("ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0"))
    diff = git("diff", "--name-only", "--no-renames", "-z", "HEAD", "--", "*.md")
    changed = set(diff.split("\0"))
    index = {}
    delta = 0
    for name in sorted(set(files.split("\0")) | changed):
        path = ROOT / name
        module_doc = name.startswith(("apps/", "packages/")) and (
            path.name == "README.md" or "docs" in Path(name).parts
        )
        if not module_doc and not name.startswith("docs/") and name not in {"AGENTS.md", "README.md"}:
            continue
        content = path.read_text(encoding="utf-8") if path.is_file() else ""
        if name in changed or name not in tracked:
            before = git("show", f"HEAD:{name}") if name in tracked else ""
            delta += len(content) - len(before)
        if not path.is_file():
            continue
        limit = 3000 if path.name in {"README.md", "design.md", "requirements.md"} else 5000
        if len(content) > limit:
            print(f"建议按章节阅读 {name} ({len(content)} 字符，建议 {limit} 以内)")
        index[path] = links(path, content)

    for path in index:
        if path.parent.name in {"design", "requirements"} and path.parent.parent.name == "docs":
            entry = path.parent.with_suffix(".md")
        elif path.parent.name == "docs" and path.parent != ROOT / "docs":
            if path.name in {"requirements.md", "design.md"}:
                continue
            entry = path.parent.parent / "README.md"
            if any(path in index.get(path.parent / item, set()) for item in ("design.md", "requirements.md")):
                continue
        else:
            continue
        if path not in index.get(entry, set()):
            print(f"缺少专题入口 {entry.relative_to(ROOT)} → {path.name}")
    print(f"检查 {len(index)} 份文档，相对 HEAD 共 {delta:+d} 字符。")


if __name__ == "__main__":
    main()
