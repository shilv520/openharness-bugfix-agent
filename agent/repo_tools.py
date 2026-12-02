"""
RepoTools — repo 检索工具三件套（定位 agent 的手脚）
====================================================

背景 reademe/升级可行性_repo定位与自主循环.md §4.2 第 2 条：工具名
read_file / grep_search / glob_search 早在 server.py:174 的 HITL safe_tools
白名单与 agent/delegation/agent_definition.py 里声明却缺实现，本文件补齐，
另加 list_dir / repo_tree 导航，供 F6 agent/localizer.py 子循环消费
（dispatch(name, args) 按名分发；工具名清单见模块级 TOOLS）。

三条约定（下游必读）：
1. 永不抛异常。方法统一返回 {ok:True, content, truncated, meta} 或
   {ok:False, error, ...}。
2. 上下文硬护栏。content 是唯一可回灌 LLM 的字段，单条 ≤2000 字符
   （repo_tree 4000），截断写死在工具层——agent prompt 是整 ctx dump，
   工具回灌是唯一安全入口。meta 是给程序消费的结构化数据（如 grep 完整
   命中），别把整个 dict dumps 进模型上下文。
3. 路径硬护栏。入参路径锁死在 root 内：绝对路径 / 盘符 / ../ 穿越 /
   符号链接出界 / Windows 设备名一律拒绝；遍历不跟随符号链接目录。

纯 stdlib，零依赖，全同步。未复用 LocalFSBackend(agent/backends/local.py)：
那是 async 读写型 Backend ABC，无输出预算，且 startswith 式越界判断可被同
前缀兄弟目录绕过；本文件是只读检索面 + 截断护栏 + relative_to 精确判定。
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

# 硬护栏常量（写死；调用方传更大值只会收到更小的结果）
MAX_CONTENT = 2000                  # 单条 content ≤2000 字符
MAX_TREE_CONTENT = 4000             # repo_tree 放宽上限（仍必须截断）
MAX_TREE_LINES = 120                # repo_tree 最多渲染行数
MAX_HIT_LINE = 160                  # grep 单条命中内容 ≤160 字符
MAX_GREP_HITS = 50                  # grep 最多命中条数
MAX_GLOB_HITS = 100                 # glob 最多命中条数
MAX_LIST_ENTRIES = 200              # list_dir 最多条目数
MAX_FILE_BYTES = 5 * 1024 * 1024    # 单文件读取上限（防超大文件拖死循环）

# 遍历/树永不进入的噪音目录（list_dir 显式指名时仍可见）
SKIP_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "node_modules",
    ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".gradle",
    "target", "build", "dist",
}

# Windows 设备名（仅 nt 拦截）：读取会挂起或指向设备
_WIN_DEVICES = ({"con", "prn", "aux", "nul"}
                | {f"com{i}" for i in range(1, 10)}
                | {f"lpt{i}" for i in range(1, 10)})

_TRUNC_MARK = "\n...[TRUNCATED]"

# F6 按名分发的工具清单——与 server.py:174 HITL safe_tools 白名单对齐
TOOLS = ("read_file", "grep_search", "glob_search", "list_dir", "repo_tree")


class RepoTools:
    """root jail 内的只读 repo 检索工具箱。方法永不抛异常。"""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _resolve(self, rel_path: str) -> Path:
        """相对路径 → root 内绝对路径。越界形式抛 PermissionError（外层折成 error）。"""
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise PermissionError(f"invalid path: {rel_path!r}")
        rel = rel_path.strip().replace("\\", "/")
        if rel.startswith("/") or os.path.isabs(rel):
            raise PermissionError(f"absolute path rejected: {rel_path!r}")
        if os.name == "nt" and len(rel) > 1 and rel[1] == ":":
            raise PermissionError(f"drive path rejected: {rel_path!r}")
        if os.name == "nt":
            for part in rel.split("/"):
                if part.split(".")[0].lower() in _WIN_DEVICES:
                    raise PermissionError(f"windows device name rejected: {rel_path!r}")
        candidate = (self.root / rel).resolve()   # resolve() 同时展开符号链接
        try:
            candidate.relative_to(self.root)      # 精确判定，防同前缀兄弟目录绕过
        except ValueError:
            raise PermissionError(f"path traversal rejected: {rel_path!r}")
        return candidate

    def _inside(self, p: Path) -> bool:
        """p（展开符号链接后）是否仍在 root 内。"""
        try:
            p.resolve().relative_to(self.root)
            return True
        except (ValueError, OSError):
            return False

    def _walk(self) -> Iterator[Tuple[Path, bool]]:
        """产出 root 内 (path, is_dir)：跳噪音目录；不跟随符号链接；出界符号链接不可见。"""
        if not self.root.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in dirnames:
                p = base / name
                if not p.is_symlink() or self._inside(p):
                    yield p, True
            for name in filenames:
                p = base / name
                if not p.is_symlink() or self._inside(p):
                    yield p, False

    @staticmethod
    def _cap(text: str, limit: int) -> Tuple[str, bool]:
        """把 text 截到 ≤limit 字符（护栏最后兜底）。"""
        if len(text) <= limit:
            return text, False
        return text[: limit - len(_TRUNC_MARK)].rstrip() + _TRUNC_MARK, True

    @classmethod
    def _ok(cls, content: str, truncated: bool = False,
            limit: int = MAX_CONTENT, **meta) -> Dict:
        content, capped = cls._cap(content, limit)
        return {"ok": True, "content": content,
                "truncated": bool(truncated or capped), "meta": meta}

    @staticmethod
    def _err(error: str) -> Dict:
        return {"ok": False, "error": error, "content": "",
                "truncated": False, "meta": {}}

    def read_file(self, rel_path: str, offset: int = 0,
                  max_chars: int = MAX_CONTENT) -> Dict:
        """读文件片段（字符偏移）。超预算截断；meta 带 total_lines/total_chars 便于续读。"""
        try:
            p = self._resolve(rel_path)
            rel = p.relative_to(self.root).as_posix() or "."
            if not p.exists():
                return self._err(f"not found: {rel_path}")
            if p.is_dir():
                return self._err(f"is a directory, use list_dir/repo_tree: {rel_path}")
            size = p.stat().st_size
            with p.open("rb") as fh:
                raw = fh.read(MAX_FILE_BYTES + 1)
            read_capped = len(raw) > MAX_FILE_BYTES
            if read_capped:
                raw = raw[:MAX_FILE_BYTES]
            if b"\x00" in raw[:4096]:            # 二进制容错：不当文本渲染，也不崩
                return self._ok(f"[binary file: {size} bytes, not shown as text]",
                                False, path=rel, size_bytes=size, binary=True)
            text = raw.decode("utf-8", errors="replace")
            total_chars, total_lines = len(text), len(text.splitlines())
            offset = max(0, int(offset))
            width = max(1, min(int(max_chars), MAX_CONTENT))
            chunk = text[offset:offset + width]
            return self._ok(chunk, offset + width < total_chars,
                            path=rel, total_lines=total_lines, total_chars=total_chars,
                            offset=offset, returned_chars=len(chunk), size_bytes=size,
                            binary=False, read_capped=read_capped,
                            offset_beyond_eof=bool(offset >= total_chars > 0))
        except Exception as e:                   # 永不抛：统一折成 error
            return self._err(f"read_file failed: {type(e).__name__}: {e}")

    def grep_search(self, pattern: str, path_glob: Optional[str] = None,
                    max_hits: int = MAX_GREP_HITS) -> Dict:
        """正则搜内容（纯 re + os.walk，不调外部命令）。完整命中在 meta.hits
        （≤max_hits 条、text ≤160 字符）；content 是 "file:line: text" 预览（≤2000，
        超出截断）。path_glob 按相对路径或 basename 做 fnmatch（'*' 可跨 '/'）。"""
        try:
            rx = re.compile(pattern)
        except Exception as e:
            return self._err(f"invalid regex {pattern!r}: {e}")
        try:
            cap = max(1, min(int(max_hits), MAX_GREP_HITS))
            hits: List[Dict] = []
            scanned = binary_skipped = huge_skipped = io_errors = 0
            more = False
            for path, is_dir in self._walk():
                if is_dir:
                    continue
                rel = path.relative_to(self.root).as_posix()
                if path_glob and not (fnmatch.fnmatch(rel, path_glob)
                                      or fnmatch.fnmatch(path.name, path_glob)):
                    continue
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        huge_skipped += 1
                        continue
                    raw = path.read_bytes()
                except OSError:
                    io_errors += 1
                    continue
                scanned += 1
                if b"\x00" in raw[:4096]:
                    binary_skipped += 1
                    continue
                lines = raw.decode("utf-8", errors="replace").splitlines()
                for lineno, line in enumerate(lines, 1):
                    if not rx.search(line):
                        continue
                    snippet = line.strip()
                    if len(snippet) > MAX_HIT_LINE:
                        snippet = snippet[:MAX_HIT_LINE - 3] + "..."
                    hits.append({"file": rel, "line": lineno, "text": snippet})
                    if len(hits) >= cap:
                        more = True
                        break
                if more:
                    break
            preview = "\n".join(f"{h['file']}:{h['line']}: {h['text']}" for h in hits)
            return self._ok(preview, False,
                            pattern=pattern, path_glob=path_glob, hit_count=len(hits),
                            more_hits_exist=more, hits=hits, files_scanned=scanned,
                            binary_skipped=binary_skipped, huge_skipped=huge_skipped,
                            io_errors=io_errors)
        except Exception as e:
            return self._err(f"grep_search failed: {type(e).__name__}: {e}")

    def glob_search(self, pattern: str, max_hits: int = MAX_GLOB_HITS) -> Dict:
        """通配匹配文件名/相对路径（文件与目录都算，目录带 '/' 后缀）。fnmatch 语义：
        '*' 可跨 '/'；Windows 大小写不敏感。命中在 meta.hits，content 为换行列表预览。"""
        try:
            cap = max(1, min(int(max_hits), MAX_GLOB_HITS))
            hits: List[str] = []
            total = 0
            for path, is_dir in self._walk():
                rel = path.relative_to(self.root).as_posix()
                if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(path.name, pattern):
                    total += 1
                    if len(hits) < cap:
                        hits.append(rel + ("/" if is_dir else ""))
            return self._ok("\n".join(hits), total > len(hits),
                            pattern=pattern, hit_count=len(hits),
                            total_matches=total, hits=hits)
        except Exception as e:
            return self._err(f"glob_search failed: {type(e).__name__}: {e}")

    def list_dir(self, rel_path: str = ".") -> Dict:
        """列一层子项（不递归）。目录带 '/' 后缀且排前。显式指名时不过滤 SKIP_DIRS
        （.git 等也能看），但条目数截断在 200。"""
        try:
            p = self._resolve(rel_path)
            if not p.exists():
                return self._err(f"not found: {rel_path}")
            if not p.is_dir():
                return self._err(f"not a directory: {rel_path}")
            try:
                children = sorted(p.iterdir(),
                                  key=lambda c: (not c.is_dir(), c.name.lower()))
            except OSError as e:
                return self._err(f"list failed: {e}")
            shown = children[:MAX_LIST_ENTRIES]
            names = [c.name + ("/" if c.is_dir() else "") for c in shown]
            n_dirs = sum(1 for c in shown if c.is_dir())
            return self._ok("\n".join(names), len(children) > MAX_LIST_ENTRIES,
                            path=p.relative_to(self.root).as_posix() or ".",
                            total_entries=len(children), shown=len(shown),
                            dirs=n_dirs, files=len(shown) - n_dirs, entries=names)
        except Exception as e:
            return self._err(f"list_dir failed: {type(e).__name__}: {e}")

    def repo_tree(self, max_depth: int = 4,
                  only_ext: Optional[Tuple[str, ...]] = ('.java',)) -> Dict:
        """目录树概览（定位循环的第一眼地图）。only_ext 非空时只显示这些扩展名的文件，
        但目录骨架保留到「任意深度命中文件」的祖先链（截到 depth_cap）——即使 .java 叶子
        比 depth_cap 更深，agent 也能看见通向它的包目录再下钻。only_ext=None 显示全部。
        content ≤4000 字符 / 120 行，超出必截断。深度钳制 1..12（真实 java 包路径较深）；
        meta.files_beyond_depth 报「匹配扩展名但深于 depth_cap」的文件数。"""
        try:
            if not self.root.is_dir():
                return self._err(f"root not a directory: {self.root}")
            depth_cap = max(1, min(int(max_depth), 12))
            exts: Optional[Set[str]] = None
            if only_ext:
                if isinstance(only_ext, str):
                    only_ext = (only_ext,)
                exts = {(e if e.startswith(".") else "." + e).lower() for e in only_ext}

            files: Set[str] = set()          # 命中且在 depth_cap 内、要显示的文件
            deep: List[str] = []             # 命中但深于 depth_cap 的文件（只用于撑骨架）
            dirs: Set[str] = set()
            beyond = 0
            for path, is_dir in self._walk():
                rel = path.relative_to(self.root).as_posix()
                depth = rel.count("/") + 1
                if is_dir:
                    if exts is None and depth <= depth_cap:
                        dirs.add(rel)
                    continue
                if exts is not None and path.suffix.lower() not in exts:
                    continue
                if depth <= depth_cap:
                    files.add(rel)
                else:
                    beyond += 1
                    if exts is not None:
                        deep.append(rel)
            if exts is not None:
                # 剪枝：保留命中文件（含超深的）的祖先目录，截到 depth_cap
                for rel in [*files, *deep]:
                    parts = rel.split("/")
                    for i in range(1, min(len(parts), depth_cap + 1)):
                        dirs.add("/".join(parts[:i]))

            kids: Dict[str, List[Tuple[str, bool, str]]] = {}
            for rel, is_dir in [(d, True) for d in dirs] + [(f, False) for f in files]:
                parts = rel.split("/")
                kids.setdefault("/".join(parts[:-1]), []).append((parts[-1], is_dir, rel))
            for v in kids.values():
                v.sort(key=lambda t: (not t[1], t[0].lower()))

            head = f"{self.root.name or str(self.root)}/  [depth<={depth_cap}"
            if exts:
                head += f", ext={','.join(sorted(exts))}"
            out = [head + "]"]
            clipped = False
            shown_files = shown_dirs = 0

            def render(parent: str, prefix: str) -> None:
                nonlocal clipped, shown_files, shown_dirs
                children = kids.get(parent, [])
                for i, (name, is_dir, key) in enumerate(children):
                    if len(out) >= MAX_TREE_LINES:
                        clipped = True
                        return
                    last = i == len(children) - 1
                    out.append(f"{prefix}{'└── ' if last else '├── '}{name}"
                               f"{'/' if is_dir else ''}")
                    if is_dir:
                        shown_dirs += 1
                        render(key, prefix + ("    " if last else "│   "))
                    else:
                        shown_files += 1

            render("", "")
            if clipped:
                out.append(f"...[clipped at {MAX_TREE_LINES} lines]")
            return self._ok("\n".join(out), clipped, limit=MAX_TREE_CONTENT,
                            max_depth=depth_cap,
                            only_ext=sorted(exts) if exts else None,
                            files_matched=len(files), files_shown=shown_files,
                            dirs_shown=shown_dirs, files_beyond_depth=beyond,
                            root=str(self.root))
        except Exception as e:
            return self._err(f"repo_tree failed: {type(e).__name__}: {e}")

    def dispatch(self, tool: str, args: Optional[Dict] = None) -> Dict:
        """F6 Act 阶段入口：按工具名分发（名字见 TOOLS）。未知工具/错误参数→error，不抛。"""
        args = args if isinstance(args, dict) else {}
        fn = getattr(self, tool, None) if tool in TOOLS else None
        if fn is None:
            return self._err(f"unknown tool: {tool!r} (available: {'/'.join(TOOLS)})")
        try:
            return fn(**args)
        except TypeError as e:                   # 参数名/个数不对
            return self._err(f"bad arguments for {tool}: {e}")
