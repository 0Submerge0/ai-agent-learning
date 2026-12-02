"""沙箱：文件类工具只允许操作 D: 与 E: 两个根之下的路径。

════════════════════════════════════════════════════════════
【这个文件只有几十行，但它是整个项目的安全底线】
模型会给出任意路径——包括 "C:\\Windows\\System32"、"..\\..\\etc" 这种。
safe_path() 是唯一的守门人：任何工具动文件之前都必须先过它。

【和 V0–V6 的区别】
V0–V6 只有一个根（项目下的 workspace/），所以检查只需要一次
「是不是 workspace 的子目录」。现在放开到 D: 与 E: 两个盘，
检查变成「是否落在**任意一个**允许的根之下」。

放开范围不等于放弃检查：越界、系统目录、符号链接穿透仍然拦住。

【读完这个文件你应该能回答】
1. 为什么先 resolve() 再 is_relative_to()？反过来会怎样？
2. 为什么相对路径需要一个 base？不指定时会落到哪个盘？
3. rel() 为什么返回带盘符的形式，而不是相对某个根？
════════════════════════════════════════════════════════════
"""

from pathlib import Path

# 允许操作的两个根。想放开到别的盘，只改这里一处。
ALLOWED_ROOTS = [Path("D:/"), Path("E:/")]

# 不给 base 时，相对路径落到这里。
# 选 D: 是因为它是更常用的数据盘。
DEFAULT_ROOT = ALLOWED_ROOTS[0]

# 这些目录即使落在允许的盘里也不碰：系统维护、回收站、安装临时目录。
# 用全小写比较（Windows 路径不区分大小写）。
DENY_PREFIXES = ("$recycle.bin", "system volume information", "config.msi")


def _is_denied(target: Path) -> bool:
    """路径里任何一段命中黑名单就拒绝。"""
    parts = [s.lower() for s in target.as_posix().split("/")]
    return any(p in DENY_PREFIXES for p in parts)


def safe_path(path: str, must_exist: bool = False, root: Path | None = None) -> Path:
    """把模型给的路径解析成绝对路径，并确认它没跑出允许的根。

    resolve() 会展开 .. 和符号链接，所以越界会先被折回真实位置，再被前缀检查拦住。

    【为什么顺序不能反】
    如果先做字符串前缀检查、再 resolve，那么
        D:/data/link -> C:\\Windows
    会在检查时看起来「以 D: 开头」，通过检查；
    但真正打开文件时 resolve 才知道它指向 C:\\Windows。
    先 resolve 就相当于「先把门打开看清楚里面是谁，再决定放不放行」。

    参数：
        path        模型给的路径。绝对路径直接用；相对路径拼在 base 下面。
        must_exist  为 True 时不存在的路径直接报错
                    （读操作要 True；创建类操作要 False，因为目标本来就还不存在）
        root        相对路径的基址。默认 DEFAULT_ROOT（D:）。
    返回：绝对路径 Path 对象
    """
    p = Path(path)
    base = (root or DEFAULT_ROOT).resolve()

    # 0) 先做便宜的字符串检查，再 resolve。
    # resolve() 对 \\server\share 或 \\?\D:\... 可能真的去连网络/碰设备，
    # 在「一眼就该拒绝」的路径上先花这个代价不值得。
    raw = str(path or "").strip()
    if not raw:
        raise ValueError("路径不能为空")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise ValueError(f"不支持网络路径或设备路径：{path}")
    # Windows 的备用数据流（D:/a.txt:hidden）能绕过 exists() 判断，
    # 覆盖时不会生成 .bak。这里直接拒绝。
    if len(raw) > 2 and ":" in raw[2:]:
        raise ValueError(f"不支持带冒号的备用数据流路径：{path}")

    # 绝对路径就原样用，相对路径就拼在 base 下面，然后统一解析成真实位置。
    target = (p if p.is_absolute() else base / p).resolve()

    # 1) 系统目录黑名单（回收站、卷影、MSI 临时目录）
    if _is_denied(target):
        raise ValueError(f"该路径属于系统目录，不允许操作：{path}")

    # 2) 必须落在任意一个允许的根之下。
    # is_relative_to 是 Python 3.9+ 的方法，比字符串 startswith 安全——
    # 它按路径段比较，D:\\data_evil 不会被误判成 D:\\data 的子目录。
    for allowed in ALLOWED_ROOTS:
        if target.is_relative_to(allowed.resolve()):
            break
    else:
        raise ValueError(
            f"路径越界，只允许操作以下磁盘：{', '.join(str(r) for r in ALLOWED_ROOTS)}（收到：{path}）"
        )

    # 3) 存在性检查放在最后：先确认安全，再看在不在。
    if must_exist and not target.exists():
        raise ValueError(f"路径不存在：{path}")

    return target


def rel(p: Path) -> str:
    """把路径转成「带盘符 + 正斜杠」的显示形式，如 D:/照片/截图/a.png。

    为什么要带盘符？因为现在有两个根。
    如果只显示「相对某个根」的片段（比如 照片/截图/a.png），
    模型把它复述回来时，我们无法判断它指的是 D: 还是 E:，
    只能赌 DEFAULT_ROOT——赌错就会把文件写到另一个盘上。

    为什么要 as_posix()？把 Windows 的反斜杠统一成正斜杠，
    避免模型看到 "a\\\\b" 这种转义后的路径而搞错。
    """
    return p.resolve().as_posix()
