"""在 Blender 里运行的代码。

这个文件有两种用法，所以它只能 import bpy 和 Python 标准库，不能 import rightofway 包里的任何东西：

1. 方式一（同一份，实时）：整个文件的源码通过现成 Blender MCP 插件的 execute_code 发进
   正在运行的 Blender，末尾再加一行调用（见 bridge.py 的 build_call）。
2. 方式二（各自一份，存盘合并）：在无界面的 Blender 里执行同样的源码，打开 .blend 文件后
   列出对象、合并、保存。

对外的入口函数只有这几个，参数和返回值都是可以转成 JSON 的 dict：
    poll(args)        列出当前场景的对象和指纹                     方式一
    run_agent(args)   原子地完成：列对象 → 保护 → 执行 AI 脚本 → 比较 → 恢复   方式一
    cleanup_scenes(args) 删掉之前实验留下的场景                         方式一
    export_objects(args) 把指定对象写进一个临时 .blend（或 base64）     方式二（实时同步）
    apply_sync(args)  把另一边导出的对象按计划放进当前场景（带核对）    方式二（实时同步）
    new_file(args)    新建一个空的 .blend                            方式二
    dump_file(args)   打开一个 .blend，列出对象和指纹                方式二
    edit_file(args)   打开一个 .blend，执行一段脚本，保存（模拟 AI 用 computer use 改自己的副本）
    merge_file(args)  打开人的 .blend，按合并计划换入/删除对象，保存到新路径   方式二
结果用 _rightofway_out() 打印在两个标记之间，调用方从标准输出里取出来。

方式一（poll、run_agent 带参数 data_units=True）里，对象引用的数据块（材质、网格、灯光数据……）各自是一个单元，
有自己的编号和面；对象的面里只记"引用了哪个数据块"。这样人改一次共用材质只记一次，恢复时也写回同一个数据块。
哪些数据块算数据块、它们有哪些面，同样从 RNA 读出，不手写。

方式一的参数带 delta=True 时（design_v0.5.md 第 16 节）：增量观察，在 Blender 里缓存每个对象、数据块的记录，
只重算可能变了的（_scan），按代号（gen / since）只交回变化。不带 delta 的调用（自测、实时同步、文件兜底、核对用的
scene_records）照旧整份算，和以前完全一样。
"""
import array
import base64
import contextlib
import math
import hashlib
import io
import json
import os
import re
import tempfile
import time
import traceback
import uuid
import zlib

import bpy

ID_KEY = "rightofway_id"                 # 对象的系统 ID，存在对象的自定义属性里
UID_KEY = "rightofway_uid"               # 盖章时的 session_uid，用来区分复制出来的对象（Shift+D 会连自定义属性一起复制）
CANDIDATE_KEY = "rightofway_candidate"   # AI 候选版本：不参与追踪
CANDIDATE_COLLECTION = "RightOfWay_AI候选"
MARK_BEGIN = "<<<RIGHTOFWAY_JSON>>>"
MARK_END = "<<<RIGHTOFWAY_END>>>"
DIGITS = 5                           # 浮点数保留的小数位，避免无意义的微小差别

# ---------------------------------------------------------------------------
# 面：由 Blender 自己的数据描述（RNA）自动得到，不针对任何对象类型手工定义。
#
#   一个对象的"面" = 它的每一个顶层属性（location、scale、data、modifiers、material_slots……），
#   外加一个"所在集合"（Blender 把集合归属存在集合那边，对象的属性里没有）。
#   面的名字和显示名都来自 Blender，换一种对象类型、换一个 Blender 版本都不用改代码。
#
# 观察代码只需要知道一件和应用有关的事：哪些属性不是"内容"，只是查看状态或者派生出来的值。
# 下面这几条规则就是全部（按 Blender 的命名习惯，不是按对象类型）。
# ---------------------------------------------------------------------------
_VIEW_NAMES = {"rna_type", "name_full", "select", "hide", "show_expanded", "is_active"}
_VIEW_PREFIXES = ("bl_", "select_", "active_")        # 选中、界面里"当前激活"的项
_ID_BOOKKEEPING = None                                 # 所有数据块共有的记账属性（引用计数、标记……），首次用到时从 RNA 读出


def _id_bookkeeping():
    global _ID_BOOKKEEPING
    if _ID_BOOKKEEPING is None:
        _ID_BOOKKEEPING = {p.identifier for p in bpy.types.ID.bl_rna.properties} - {"name"}
    return _ID_BOOKKEEPING


def _content_props(struct):
    """一个结构体里算作"内容"的属性。"""
    is_id = isinstance(struct, bpy.types.ID)
    skip_id = _id_bookkeeping() if is_id else ()
    for p in struct.bl_rna.properties:
        pid = p.identifier
        if pid in skip_id or pid in _VIEW_NAMES or pid.startswith(_VIEW_PREFIXES):
            continue
        if pid.endswith("_index") and not p.is_animatable:
            continue                                   # 界面列表里选中第几项
        if p.type in ("POINTER", "COLLECTION"):
            yield p
            continue
        if p.is_readonly:
            continue                                   # 只读的都是派生值或记账
        if p.type == "FLOAT" and not p.is_animatable and getattr(p, "array_length", 0) >= 3:
            continue                                   # 派生的矩阵、尺寸（matrix_world、dimensions）
        yield p


_PROPS = {}


def _content_ids(struct):
    """_content_props 的 (属性名, 类型)，按 RNA 类型记住（同一类型的结构每次扫描要过成千上万次）。
    属性个数变了（插件新注册了属性）就重新算。只给只读名字和类型的地方用。"""
    try:
        key = (type(struct), len(struct.bl_rna.properties))
    except Exception:
        return [(p.identifier, p.type) for p in _content_props(struct)]
    hit = _PROPS.get(key)
    if hit is None:
        hit = _PROPS[key] = [(p.identifier, p.type) for p in _content_props(struct)]
    return hit


def _base_name(name):
    """去掉 Blender 自动加的 .001 后缀。"""
    return re.sub(r"\.\d{3}$", "", name)


_STAMPING = None    # 增量扫描时：(前缀, 新编号, 新盖章的数据块)。和 ensure_ids 一样给对象引用的数据块盖章，只是边算边盖


def _stamp_new(v):
    prefix, new, made = _STAMPING
    cid = prefix + uuid.uuid4().hex[:10]
    v[ID_KEY] = cid
    uid = getattr(v, "session_uid", None)
    if uid is not None:
        v[UID_KEY] = uid
    new.append(cid)
    made.append(v)


_DEPS = None    # 增量观察：算一条记录时用到的别的数据块 {session_uid: (种类, 当时的值, 数据块)}；None 表示不记


def _note(idb, kind, value):
    """记下这条记录用到了 idb（增量观察据此判断它变了要不要重算这条记录，design_v0.5.md 第 16 节）。"""
    try:
        _DEPS[idb.session_uid] = (kind, value, idb)
    except Exception:
        pass


def _ref(idb):
    """对另一个数据块的引用：只记它是谁。单独追踪的数据块按编号记，改名不算变。"""
    if idb is None:
        return None
    if isinstance(idb, bpy.types.Object):
        r = "obj:" + str(idb.get(ID_KEY) or idb.name)
    elif _is_unit_data(idb):
        r = "data:" + str(idb[ID_KEY])
    else:
        r = "id:" + type(idb).__name__ + ":" + _base_name(idb.name)
    if _DEPS is not None:
        _note(idb, "ref", r)
    return r


_DATA_UNITS = False      # 方式一：对象引用的数据块各自是一个单元（poll、run_agent 的参数 data_units）


def _set_data_units(args):
    global _DATA_UNITS
    _DATA_UNITS = bool((args or {}).get("data_units"))


def _is_unit_data(idb):
    """单独作为单元追踪的数据块：盖过章、不是对象、不是内嵌数据、不来自链接的库。"""
    try:
        return (_DATA_UNITS and isinstance(idb, bpy.types.ID) and not isinstance(idb, bpy.types.Object)
                and idb.library is None and not getattr(idb, "is_embedded_data", False) and bool(idb.get(ID_KEY)))
    except Exception:
        return False


def _val(v):
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return round(v, DIGITS)
    if isinstance(v, (set, frozenset)):
        return sorted(str(x) for x in v)
    try:
        return [_val(x) for x in v]
    except TypeError:
        return str(v)


def _md5(obj):
    return hashlib.md5(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


BULK = 64          # 超过这么多项的集合（网格顶点等）用 foreach_get 整块取值
MAX_DEPTH = 4


def _bulk(coll):
    """大集合：对每个数值属性整块取出来算哈希。"""
    n = len(coll)
    h = hashlib.md5(f"n{n}".encode())
    first = coll[0]
    for p in _content_props(first):
        if p.type not in ("FLOAT", "INT", "BOOLEAN"):
            continue
        width = max(1, getattr(p, "array_length", 0) or 1)
        if getattr(p, "is_array", False):
            try:                                       # 抽查几项：长度不固定的数组（例如多边形的顶点列表）跳过，由别的属性覆盖
                if any(len(getattr(coll[i], p.identifier)) != width for i in {0, n // 4, n // 2, 3 * n // 4, n - 1}):
                    continue
            except TypeError:
                continue
        try:
            if p.type == "BOOLEAN":
                buf = [False] * (n * width)
                coll.foreach_get(p.identifier, buf)
                h.update(p.identifier.encode() + bytes(bytearray(1 if x else 0 for x in buf)))
            else:
                buf = array.array("f" if p.type == "FLOAT" else "i", [0]) * (n * width)
                coll.foreach_get(p.identifier, buf)
                h.update(p.identifier.encode() + buf.tobytes())
            if _TRACE is not None:
                _TRACE.add((type(first).__name__, p.identifier))
        except Exception:
            continue                                   # 长度不固定的数组等，跳过
    return "bulk:" + h.hexdigest()[:12]


def _walk(v, depth, cache, in_object):
    """把一个属性值变成可以比较的结构。
    in_object=True 表示在对象自己的面里：引用到的数据块（网格、材质）连内容一起算，
    这样 AI 改了共用材质的颜色，用这个材质的对象的"材质"面会变。
    在数据块内容里再遇到的引用只记它是谁，避免重复计算。"""
    if v is None or isinstance(v, (bool, int, float, str)):
        return _val(v)
    if isinstance(v, bpy.types.ID):
        if getattr(v, "is_embedded_data", False):
            return _id_content(v, cache)               # 内嵌数据（材质的节点树）算作内容
        if in_object and not isinstance(v, bpy.types.Object):
            if "collect" in cache:                     # 只是找出对象引用了哪些数据块
                if v.library is None:
                    cache["collect"][v.as_pointer()] = v
                return None
            if _STAMPING is not None and _DATA_UNITS and v.library is None and not v.get(ID_KEY):
                _stamp_new(v)                          # 增量扫描：对象引用的、还没编号的数据块，算到它时盖章
            if _is_unit_data(v):
                return _ref(v)                         # 数据块单独成单元：对象这一面只记引用了哪个
            return [_ref(v), _id_content(v, cache)]
        return _ref(v)
    if isinstance(v, bpy.types.bpy_prop_collection):
        if len(v) == 0:
            return []
        if len(v) > BULK:
            return _bulk(v)
        return [_walk_struct(x, depth + 1, cache, in_object) for x in v
                if not str(getattr(x, "name", "")).startswith(".")]      # 以 . 开头的是内部数据（例如选中状态）
    if isinstance(v, bpy.types.bpy_struct):
        if depth >= 1:
            for key in ("identifier", "name"):         # 嵌套结构里指向别处的指针（例如节点连线）只记名字
                if key in v.bl_rna.properties:
                    return f"{type(v).__name__}:{getattr(v, key)}"
        return _walk_struct(v, depth + 1, cache, in_object)
    return _val(v)


_TRACE = None     # 自测用：算指纹时读了哪些 (结构类型, 属性)；None 表示不记


def _walk_struct(s, depth, cache, in_object):
    if depth > MAX_DEPTH:
        return None
    out = {}
    is_id = isinstance(s, bpy.types.ID)
    if _TRACE is not None:
        _TRACE.add((type(s).__name__, "#walked"))
    for pid, ptype in _content_ids(s):
        if is_id and pid == "name":
            continue      # 数据块的名字属于"它是谁"（由引用记录），不属于内容
        if _TRACE is not None:
            _TRACE.add((type(s).__name__, pid))
        try:
            v = getattr(s, pid)
        except Exception:
            continue
        if (ptype == "COLLECTION" and is_id and len(v) > 0
                and isinstance(v[0], bpy.types.ID)):
            continue      # 数据块里的"引用列表"（例如网格的材质列表）在拥有它的对象那一面上已经算过
        out[pid] = _walk(v, depth, cache, in_object)
    try:
        keys = [k for k in s.keys() if not k.startswith("rightofway_")]      # 自定义属性（几何节点的输入也在这里）
        if keys:
            out["[props]"] = sorted((k, repr(s[k].to_dict() if hasattr(s[k], "to_dict") else
                                            s[k].to_list() if hasattr(s[k], "to_list") else s[k])) for k in keys)
    except Exception:
        pass
    return out


def _id_content(idb, cache):
    """数据块的内容指纹（同一次调用里按指针缓存）。增量观察时，内容里用到的别的数据块也算这条记录用到的，
    所以连同缓存一起记下，第二次用到时照样算进去。"""
    global _DEPS
    key = ("content", idb.as_pointer())
    hit = cache.get(key)
    if hit is None:
        outer = _DEPS
        if outer is not None:
            _DEPS = {}
        try:
            fp = _md5(_walk_struct(idb, 1, cache, in_object=False))
        finally:
            inner, _DEPS = _DEPS, outer
        hit = cache[key] = (fp, inner)
    if _DEPS is not None:
        # 内嵌的（材质的节点树）、链接进来的：更新时 depsgraph 会报；别的（没有单独追踪的本地数据块）每次都重算
        stable = bool(getattr(idb, "is_embedded_data", False)) or idb.library is not None
        _note(idb, "content", stable)
        if hit[1]:
            _DEPS.update(hit[1])
    return hit[0]


_EXTRA_FACES = ("users_collection",)   # 对象属性里没有、但属于对象状态的：所在的集合


def object_faces(o, cache, old=None, raws=None):
    """对象的每个面一个指纹。增量观察时给 old（上次每个面的 (原始值, 指纹)）和 raws（这次的记在这里）：
    原始值没变的面直接用上次的指纹，不再算 JSON 和 MD5（指纹和全量算的完全一样）。"""
    faces = {}
    for pid, _ in _content_ids(o):
        try:
            v = getattr(o, pid)
        except Exception:
            continue
        raw = _walk(v, 0, cache, in_object=True)
        faces[pid] = _fp_of(pid, raw, old, raws)
    colls = list(o.users_collection)
    if _DEPS is not None:
        for c in colls:
            _note(c, "name", c.name)
    faces["users_collection"] = _fp_of("users_collection", sorted(c.name for c in colls), old, raws)
    return faces


def _fp_of(face, raw, old, raws):
    if raws is None:
        return _md5(raw)
    hit = old.get(face) if old else None
    fp = hit[1] if hit is not None and hit[0] == raw else _md5(raw)
    raws[face] = (raw, fp)
    return fp


def face_labels():
    """面的显示名，来自 Blender 自己的界面文字（Blender 界面是中文时就是中文）。
    方式一里再加上追踪的数据块那些类型的属性名（对象的同名属性优先）。"""
    tr = getattr(bpy.app.translations, "pgettext_iface", lambda x: x)
    labels = {p.identifier: tr(p.name) for p in bpy.types.Object.bl_rna.properties}
    labels["users_collection"] = tr("Collections")
    if _DATA_UNITS:
        seen = set()
        for idb, _ in _tracked_data():
            t = type(idb)
            if t in seen:
                continue
            seen.add(t)
            for p in idb.bl_rna.properties:
                labels.setdefault(p.identifier, tr(p.name))
        labels.setdefault("[props]", tr("Custom Properties"))
    return labels


# ---------------------------------------------------------------------------
# 数据块（方式一）：对象引用的材质、网格、灯光数据……各自是一个单元
# ---------------------------------------------------------------------------
_DATA_COLLS = None


def _data_collections():
    """bpy.data 里装数据块的集合名，从 RNA 读出。对象单独追踪，不在其中。"""
    global _DATA_COLLS
    if _DATA_COLLS is None:
        names = []
        for p in bpy.types.BlendData.bl_rna.properties:
            if p.type != "COLLECTION" or p.identifier == "objects":
                continue
            if getattr(p.fixed_type, "identifier", None) == "ID":
                # 元素类型是抽象的 ID：这是把别的集合合在一起看的视图（Blender 5.2 里的 bpy.data.all_ids，5.0 里没有），
                # 不是装数据块的地方。算进来的话每个数据块会出现两次，对象也会被当成数据块
                continue
            try:
                coll = getattr(bpy.data, p.identifier)
            except Exception:
                continue
            if isinstance(coll, bpy.types.bpy_prop_collection):
                names.append(p.identifier)
        _DATA_COLLS = names
    return _DATA_COLLS


def _tracked_data():
    """盖过章的数据块：[(数据块, 所在集合名)]。还在文件里就追踪（没有对象用它也一样），从 bpy.data 里移除才算删除。"""
    out = []
    for cname in _data_collections():
        for idb in getattr(bpy.data, cname):
            try:
                if (isinstance(idb, bpy.types.ID) and idb.library is None and idb.get(ID_KEY)
                        and not getattr(idb, "is_embedded_data", False)):
                    out.append((idb, cname))
            except Exception:
                continue
    return out


def _find_data(cid, exclude=()):
    for idb, cname in _tracked_data():
        if idb.get(ID_KEY) == cid and idb.as_pointer() not in exclude:
            return idb, cname
    return None, None


def _data_refs(objs):
    """这些对象直接引用的数据块（不是对象、不是内嵌数据、不来自链接的库）。和算指纹时走同一条路径。"""
    cache = {"collect": {}}
    for o in objs:
        for p in _content_props(o):
            if p.type not in ("POINTER", "COLLECTION"):
                continue
            try:
                v = getattr(o, p.identifier)
            except Exception:
                continue
            _walk(v, 0, cache, in_object=True)
    return list(cache["collect"].values())


def _ensure_data_ids(objs, prefix):
    """给对象引用的数据块盖章。复制出来的数据块（ID.copy() 连自定义属性一起复制）带着原来的编号，这里区分开。"""
    _dedupe_data()
    return _stamp_refs(objs, prefix)


def _dedupe_data():
    """同一个编号有几个数据块（复制出来的）：留下原来那个（盖章时记的 session_uid 对得上的），别的去掉编号。"""
    _dedupe_list(_tracked_data())


def _stamp_refs(objs, prefix, made=None):
    """这些对象引用的、还没有编号的数据块盖章。返回新编号；made 给了的话，盖了章的数据块也放进去。"""
    new = []
    for idb in _data_refs(objs):
        if not idb.get(ID_KEY):
            idb[ID_KEY] = prefix + uuid.uuid4().hex[:10]
            new.append(idb[ID_KEY])
            uid = getattr(idb, "session_uid", None)
            if uid is not None:
                idb[UID_KEY] = uid
            if made is not None:
                made.append(idb)
    return new


def data_faces(idb, cache):
    """数据块的每个面一个指纹：它的每个顶层属性，引用别的数据块的只记引用，外加自定义属性。"""
    faces = {}
    for pid, ptype in _content_ids(idb):
        try:
            v = getattr(idb, pid)
        except Exception:
            continue
        if (ptype == "COLLECTION" and len(v) > 0 and isinstance(v[0], bpy.types.ID)):
            faces[pid] = _md5([_ref(x) for x in v])       # 引用列表（例如网格上的材质）
            continue
        faces[pid] = _md5(_walk(v, 0, cache, in_object=False))
    try:
        keys = [k for k in idb.keys() if not k.startswith("rightofway_")]
        if keys:
            faces["[props]"] = _md5(sorted((k, repr(idb[k].to_dict() if hasattr(idb[k], "to_dict") else
                                                    idb[k].to_list() if hasattr(idb[k], "to_list") else idb[k]))
                                           for k in keys))
    except Exception:
        pass
    return faces


def _data_display(idb):
    tr = getattr(bpy.app.translations, "pgettext_iface", lambda x: x)
    return f"{idb.name}（{tr(idb.bl_rna.name)}）"


def _rec_data(idb, cname, cache):
    """一个数据块的记录（不带值）。全量（records）和增量（_scan）用的是同一个函数。"""
    aspects = data_faces(idb, cache)
    cfp, fp = _fps(aspects)
    return {"id": idb[ID_KEY], "name": idb.name, "type": "data:" + type(idb).__name__, "kind": "data", "coll": cname,
            "display": _data_display(idb), "cfp": cfp, "fp": fp, "aspects": aspects, "parent": None,
            "collections": [], "editing": False, "selected": False, "users": idb.users}


def _add_values(rec, x, old):
    """给记录带上面的值（文字）：old 是上次看到的 {面: 指纹}，只带和它不一样的面；old 为 None 带全部。"""
    aspects = rec["aspects"]
    want = list(aspects) if old is None else [f for f, fp_ in aspects.items() if old.get(f) != fp_]
    if want:
        rec["values"] = object_values(x, [f for f in want if f != "[props]"] if rec.get("kind") == "data" else want)
    return rec


def _data_record(idb, cname, cache, values, known):
    rec = _rec_data(idb, cname, cache)
    if values is not None:
        _add_values(rec, idb, None if values == "all" else values.get(rec["id"]))
    return rec


# ---------------------------------------------------------------------------
# 面的值：写成一小段人能读懂的文字，用来告诉 AI"原来是多少、现在是多少"。
# 只看 RNA 的类型（数字、向量、枚举、引用、列表……），不看属性名，所以对任何对象类型都一样。
# ---------------------------------------------------------------------------
MAX_SHOW = 60


def _fmt(x):
    s = f"{x:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _show_value(p, v):
    tr = getattr(bpy.app.translations, "pgettext_iface", lambda x: x)
    t = p.type
    if t == "POINTER":
        if v is None:
            return tr("None")
        if isinstance(v, bpy.types.ID):
            return v.name
        return None                                    # 嵌套结构：只说"变了"
    if t == "COLLECTION":
        n = len(v)
        names = [str(getattr(x, "name", "") or "") for x in list(v)[:5]]
        names = [x for x in names if x and not x.startswith(".")]
        return f"{n} 项" + (("：" + "、".join(names) + ("…" if n > 5 else "")) if names else "")
    if t == "ENUM":
        if getattr(p, "is_enum_flag", False):
            return "、".join(sorted(str(x) for x in v)) or tr("None")
        item = p.enum_items.get(v) if isinstance(v, str) else None
        return tr(item.name) if item is not None else str(v)
    if t == "STRING":
        return str(v)
    dims = [d for d in (getattr(p, "array_dimensions", None) or ()) if d]
    is_arr = getattr(p, "is_array", False) and (getattr(p, "array_length", 0) or 0) > 0
    rot = getattr(p, "unit", "") == "ROTATION"

    def one(x):
        if t == "BOOLEAN":
            return "是" if x else "否"
        if t == "FLOAT":
            return _fmt(math.degrees(x)) + "°" if rot else _fmt(x)
        return str(x)
    if is_arr:
        if len(dims) > 1:
            return f"{math.prod(dims)} 个数"
        vals = list(v)
        if len(vals) > 4:
            return f"{len(vals)} 个数"
        return "(" + ", ".join(one(x) for x in vals) + ")"
    return one(v)


def object_values(o, faces):
    """对象指定几个面的值（文字）。取不到的面不返回，调用方只说"变了"。"""
    out = {}
    for face in faces:
        try:
            if face == "users_collection":
                out[face] = "、".join(sorted(c.name for c in o.users_collection)) or "无"
                continue
            p = o.bl_rna.properties.get(face)
            if p is None:
                continue
            text = _show_value(p, getattr(o, face))
            if text is not None:
                out[face] = text if len(text) <= MAX_SHOW else text[:MAX_SHOW] + "…"
        except Exception:
            continue
    return out


def _fps(faces):
    """内容指纹（不含名字）和完整指纹。"""
    keys = sorted(faces)
    return (_md5([faces[k] for k in keys if k != "name"]), _md5([faces[k] for k in keys]))


# ---------------------------------------------------------------------------
# 对象编号
# ---------------------------------------------------------------------------
def _scene(args):
    name = (args or {}).get("scene")
    if name:
        sc = bpy.data.scenes.get(name)
        if sc is None:
            raise RuntimeError(f"找不到场景：{name}")
        return sc
    return bpy.context.scene


def _tracked(scene):
    """这个场景里需要追踪的对象：本地对象，不是 AI 候选，不在候选集合里。"""
    cand = bpy.data.collections.get(CANDIDATE_COLLECTION)
    cand_objs = set(o.as_pointer() for o in cand.all_objects) if cand else set()
    return [o for o in scene.objects
            if o.library is None and not o.get(CANDIDATE_KEY) and o.as_pointer() not in cand_objs]


def ensure_ids(scene, prefix="h-", deterministic=False):
    """给没有编号的对象盖章。复制出来的对象会带着原对象的编号，这里把它们区分开。

    deterministic=True 用于方式二：同一个文件无论打开几次，没盖章的对象都得到同样的编号
    （由名字算出）。前缀区分是人那一份（h-）还是 AI 那一份（a-）新建的，避免两边同名对象撞号。
    """
    new, objs = _ensure_obj_ids(scene, prefix, deterministic)
    if _DATA_UNITS and not deterministic:
        new += _ensure_data_ids(sorted(objs, key=lambda o: o.name), prefix)
    return new


def _ensure_obj_ids(scene, prefix, deterministic=False):
    """ensure_ids 的对象部分（不管数据块）：去掉复制出来的重复编号，给没编号的盖章。返回 (新编号, 按名字排的对象)。"""
    tracked = _tracked(scene)
    if not deterministic:                            # 常见情况：都有编号、没有重复，也不用改记下的 session_uid
        seen, ok = set(), True
        for o in tracked:
            cid = o.get(ID_KEY)
            if not cid or cid in seen or o.get(UID_KEY) != o.session_uid:
                ok = False
                break
            seen.add(cid)
        if ok:
            return [], tracked
    objs = sorted(tracked, key=lambda o: o.name)
    groups = {}
    for o in objs:
        cid = o.get(ID_KEY)
        if cid:
            groups.setdefault(cid, []).append(o)
    for cid, group in groups.items():
        if len(group) > 1:
            keeper = next((o for o in group if o.get(UID_KEY) == getattr(o, "session_uid", None)), group[0])
            for o in group:
                if o is not keeper:
                    del o[ID_KEY]
    new = []
    for o in objs:
        if not o.get(ID_KEY):
            suffix = hashlib.md5(o.name.encode("utf-8")).hexdigest()[:10] if deterministic else uuid.uuid4().hex[:10]
            o[ID_KEY] = prefix + suffix
            new.append(o[ID_KEY])
        if not deterministic:
            uid = getattr(o, "session_uid", None)
            if uid is not None and o.get(UID_KEY) != uid:
                o[UID_KEY] = uid
    return new, objs


def _view_layer(scene):
    try:
        if bpy.context.scene == scene and bpy.context.view_layer is not None:
            return bpy.context.view_layer
    except Exception:
        pass
    return scene.view_layers[0] if len(scene.view_layers) else None


def _selected(o, vl):
    try:
        return bool(o.select_get(view_layer=vl)) if vl is not None else bool(o.select_get())
    except Exception:
        return False


def _rec_obj(o, cache, old=None, raws=None):
    """一个对象的记录（不带值、选中状态）。编辑模式中的对象先把网格同步出来再算指纹。全量和增量用的是同一个函数
    （增量时带上 old / raws，见 object_faces）。"""
    editing = o.mode == "EDIT"
    if editing:
        try:
            o.update_from_editmode()
        except Exception:
            pass
    aspects = object_faces(o, cache, old, raws)
    cfp, fp = _fps(aspects)
    return {"id": o.get(ID_KEY), "name": o.name, "type": o.type, "cfp": cfp, "fp": fp, "aspects": aspects,
            "parent": (o.parent.get(ID_KEY) if o.parent else None),
            "collections": sorted(c.name for c in o.users_collection), "editing": editing}


def records(scene, values=None, only=None):
    """列出对象：{编号: {名字、类型、指纹……}}。编辑模式中的对象先把网格同步出来再算指纹。

    values：None 不带面的值；"all" 带上所有面的值；
            {编号: {面: 指纹}}（上次看到的）则只带和上次不一样的面的值（新对象带全部），这样每次传的数据很少。
    only：只列这些编号的对象。"""
    cache = {}
    out = {}
    vl = _view_layer(scene)
    for o in _tracked(scene):
        cid = o.get(ID_KEY)
        if not cid or (only is not None and cid not in only):
            continue
        rec = _rec_obj(o, cache)
        rec["selected"] = _selected(o, vl)
        if values is not None:
            _add_values(rec, o, None if values == "all" else values.get(cid))
        out[cid] = rec
    if _DATA_UNITS:
        for idb, cname in _tracked_data():
            cid = idb.get(ID_KEY)
            if only is not None and cid not in only:
                continue
            out[cid] = _data_record(idb, cname, cache, values, None)
    return out


def _find(scene, cid, exclude=()):
    for o in _tracked(scene):
        if o.get(ID_KEY) == cid and o.as_pointer() not in exclude:
            return o
    return None


# ---------------------------------------------------------------------------
# 增量观察（design_v0.5.md 第 16 节）
#
# 以前每次调用都把整个场景重算一遍（几百个对象就要几秒）。现在在 Blender 里缓存每个对象、数据块的记录，只重算可能变了的：
#   - depsgraph_update_post 回调把更新了的数据块记为"脏"（_watching）；
#   - depsgraph 不通知的改动（自定义属性、没有更新回调的属性……）在哪些地方，由自测测出来（_watch_test，不手写，P4），
#     每次扫描都把这些地方取一遍（_sig），和上次不一样就重算；
#   - 不在 depsgraph 里的（隐藏的对象、没人用的数据块）、不在物体模式的，每次都重算；
#   - 记录里用到的别的数据块（引用的名字、内嵌的节点树……，_DEPS）也记下来，它们变了也重算；
#   - 新建、删除、编号变了：每次把编号比一遍；
#   - 回调不在了（打开过文件）、撤销/重做、depsgraph 换了：缓存作废，全部重算，和缓存比出变化；
#   - 轮询时每隔一段做一次全量核对，增量漏掉的如实报告（missed），由会话记为来源不明。
# 会话按代号（gen = [缓存编号, 第几版]）对齐：带上它上次对齐到的代号（since），只收这之后变了的记录。
# ---------------------------------------------------------------------------
VERIFY_EVERY = 100       # 轮询时，每这么多次扫描做一次全量核对
MAX_CACHES = 4           # 最多给几个场景留缓存
MAX_DEAD = 20000         # 删除记录最多留多少条（更早的代号就只能整份给）
WATCH_DEPTH = 3          # 自测往下改几层（面 → 子结构、第一项 → 再往下）
_PROBE_PROP = "rw_probe"


def _unwatch():
    """去掉回调（进程退出时；pip 装的 bpy 留着回调退出时会卡住）。"""
    try:
        for lst in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
            for f in list(lst):
                if getattr(f, "_rightofway", False):
                    lst.remove(f)
    except Exception:
        pass


def _watching():
    """注册回调：depsgraph 每次更新，把更新了的数据块记为"脏"；撤销、重做，缓存作废。
    只存在于运行期间、不进文件（P3）；不是 persistent 的，打开别的文件时 Blender 会去掉它们。
    回调都在，返回 True；不在（第一次、打开过文件、被别的代码去掉了）就重新注册、丢掉所有缓存，返回 False。"""
    st = _state()
    lists = (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post)
    mine = st.obs_handlers
    if mine and all(f in lst for f, lst in zip(mine, lists)):
        return True
    _unwatch()
    import sys as _sys

    def on_update(scene, depsgraph):
        s = _sys.modules.get("_rightofway_state")
        if s is None:
            return
        p = s.obs_pending
        try:
            for u in depsgraph.updates:
                p.add(u.id.original.session_uid)
        except Exception:
            s.obs_reset += 1                          # 读不出是谁更新了：缓存作废
        if len(p) > 1000000:
            p.clear()
            s.obs_reset += 1

    def on_undo(*_args):
        s = _sys.modules.get("_rightofway_state")
        if s is not None:
            s.obs_reset += 1

    on_update._rightofway = on_undo._rightofway = True
    st.obs_handlers = (on_update, on_undo, on_undo)
    for f, lst in zip(st.obs_handlers, lists):
        lst.append(f)
    if not st.obs_atexit:
        import atexit
        atexit.register(_unwatch)
        st.obs_atexit = True
    st.obs.clear()
    st.obs_pending.clear()
    st.obs_reset += 1
    return False


def _take_pending(st):
    """回调攒下的"脏"分给每个缓存（每个场景一个缓存，各自取走）。"""
    p = st.obs_pending
    if p:
        for c in st.obs.values():
            c["dirty"] |= p
        p.clear()


def _flush(vl):
    """让 depsgraph 把攒着的更新报出来（回调随之记下脏的数据块）。返回这个视图层的 depsgraph。"""
    if vl is None:
        return None
    try:
        vl.update()
        return vl.depsgraph
    except Exception:
        return None


def _dg_ids(dg):
    try:
        return {x.original.session_uid for x in dg.ids}
    except Exception:
        return None


def _new_cache():
    return {"epoch": uuid.uuid4().hex[:8], "n": 0, "recs": {}, "rev": {}, "prev": {}, "dead": {}, "floor": 0,
            "uid": {}, "deps": {}, "sig": {}, "dirty": set(), "reset": None, "dg": None, "sel": set(),
            "labels": None, "labels_n": 0, "types": None, "scans": 0, "used": 0.0, "new": [], "raw": {}}


def _type_key(x):
    return "Object" if isinstance(x, bpy.types.Object) else type(x).__name__


# --- 静默的地方：每次扫描都取一遍 -----------------------------------------------
def _sig(x):
    """x 上 depsgraph 不通知的那些地方现在的值（自测测出来的路径）。这种类型还没测过、或者测不了：None（每次重算）。"""
    spec = _state().watch.get(_type_key(x))
    if not spec or spec.get("volatile"):
        return None
    fn = spec.get("fn")
    if fn is None:
        spec["tree"] = spec.get("tree") or _compile(spec["paths"])
        try:
            fn = _sig_fn(spec["tree"])
        except Exception:
            fn = False
        spec["fn"] = fn
    if fn:
        try:
            return fn(x)
        except Exception:
            pass                                      # 哪一步出错了：逐步取（每一步单独记错误），结果一样
    return _sig_tree(x, spec["tree"])


def _sig_fn(tree):
    """把路径树编成一个 Python 函数（每次扫描对每个对象都要取一遍，逐步解释太慢）。
    结果和 _sig_tree 完全一样（出错时调用方退回 _sig_tree）。"""
    import keyword
    helpers, n = [], [0]

    def new():
        n[0] += 1
        return n[0]

    def attr(var, step):
        return f"getattr({var}, {step!r})" if keyword.iskeyword(step) or not step.isidentifier() else f"{var}.{step}"

    def gen(node, var, out, ind, lines):
        for step, sub in node.items():
            if step is None:
                lines.append(f"{ind}{out}.append({var} if {var}.__class__ in _SC else _sv({var}))")
                continue
            lines.append(f"{ind}if {var} is None:")
            lines.append(f"{ind}    {out}.append(None)")
            lines.append(f"{ind}else:")
            i2 = ind + "    "
            if step == "*":
                k = new()
                body = [f"def _i{k}(v):", "    o = []"]
                gen(sub, "v", "o", "    ", body)
                body.append("    return o")
                helpers.append("\n".join(body))
                if all(c is not None and set(t) == {None} for c, t in sub.items()):
                    lines.append(f"{i2}{out}.append([_sc({var}, c) for c in {list(sub)!r}] if len({var}) > BULK "
                                 f"else [_i{k}(it) for it in {var}])")
                else:
                    lines.append(f"{i2}{out}.append([_i{k}(it) for it in {var}])")
            elif step == "[props]":
                lines.append(f"{i2}{out}.append(_ps({var}))")
            elif step == "#name":
                lines.append(f"{i2}{out}.append({var}.name)")
            elif step == "#colls":
                lines.append(f"{i2}{out}.append(sorted(c.name for c in {var}.users_collection))")
            else:
                k = new()
                if step.startswith("@"):
                    lines.append(f"{i2}v{k} = {var}.get({step[1:]!r})")
                else:
                    lines.append(f"{i2}v{k} = {attr(var, step)}")
                lines.append(f"{i2}o{k} = []")
                gen(sub, f"v{k}", f"o{k}", i2, lines)
                lines.append(f"{i2}{out}.append(o{k})")

    main = ["def _f(x):", "    o = []"]
    gen(tree, "x", "o", "    ", main)
    main.append("    return o")
    env = {"_sv": _sig_val, "_sc": _sig_column, "_ps": _props_sig, "BULK": BULK,
           "_SC": frozenset((bool, int, float, str, type(None)))}
    exec(compile("\n\n".join(helpers + ["\n".join(main)]), "<rightofway_sig>", "exec"), env)
    return env["_f"]


def _compile(paths):
    """路径按前缀合成一棵树：同一个前缀只取一次。"""
    root = {}
    for path in paths:
        node = root
        for step in path:
            node = node.setdefault(step, {})
        node[None] = True
    return root


def _sig_changed(c, cid, x):
    old = c["sig"].get(cid)
    return old is None or _sig(x) != old


def _sig_tree(v, node):
    out = []
    for step, sub in node.items():
        if step is None:
            out.append(_sig_val(v))
            continue
        if v is None:
            out.append(None)
            continue
        try:
            if step == "*":
                if len(v) > BULK and all(k is not None and set(t) == {None} for k, t in sub.items()):
                    out.append([_sig_column(v, k) for k in sub])          # 大集合的几列：整块取
                else:
                    out.append([_sig_tree(item, sub) for item in v])
            elif step == "[props]":
                out.append(_props_sig(v))
            elif step == "#name":
                out.append(v.name)
            elif step == "#colls":
                out.append(sorted(c.name for c in v.users_collection))
            elif step.startswith("@"):
                out.append(_sig_tree(v.get(step[1:]), sub))          # 集合里按名字取的一项
            else:
                out.append(_sig_tree(getattr(v, step), sub))
        except Exception as e:
            out.append("!" + type(e).__name__)
    return out


def _sig_path(v, path, i):
    """一条路径的值（自测里比较、量快慢用）。"""
    if i == len(path):
        return _sig_val(v)
    if v is None:
        return None
    step = path[i]
    if step == "*":
        if i + 2 == len(path) and len(v) > BULK:
            return _sig_column(v, path[i + 1])
        return [_sig_path(item, path, i + 1) for item in v]
    if step == "[props]":
        return _props_sig(v)
    if step == "#name":
        return v.name
    if step == "#colls":
        return sorted(c.name for c in v.users_collection)
    if step.startswith("@"):
        return _sig_path(v.get(step[1:]), path, i + 1)
    return _sig_path(getattr(v, step), path, i + 1)


def _sig_val(v):
    """一个值的快照（比较用；向量、数组复制出来，不留 Blender 里的引用）。"""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, bpy.types.ID):
        return ("id", v.session_uid)
    if isinstance(v, bpy.types.bpy_prop_collection):
        if len(v) == 0:
            return ()
        if isinstance(v[0], bpy.types.ID):
            return [("id", x.session_uid) for x in v]
        return _walk(v, 0, {}, False)
    if isinstance(v, bpy.types.bpy_struct):
        return _walk_struct(v, 1, {}, False)
    if isinstance(v, (set, frozenset)):
        return tuple(sorted(str(x) for x in v))
    try:
        t = tuple(v)
    except TypeError:
        return str(v)
    if t and hasattr(t[0], "__len__") and not isinstance(t[0], str):
        return tuple(tuple(r) for r in t)
    return t


_FIXED = {}


def _sig_column(coll, prop):
    """大集合的一列：整块取出来算校验和。取不了整块（长度不固定的数组）就逐项取。"""
    p = coll[0].bl_rna.properties.get(prop)
    if p is None:
        return None
    n = len(coll)
    if p.type in ("FLOAT", "INT", "BOOLEAN"):
        width = max(1, getattr(p, "array_length", 0) or 1)
        fixed = True
        if getattr(p, "is_array", False):
            key = (type(coll[0]).__name__, prop)
            fixed = _FIXED.get(key)
            if fixed is None:
                try:                                   # 抽查几项（和 _bulk 一样）：长度不固定的数组逐项取
                    fixed = all(len(getattr(coll[i], prop)) == width for i in {0, n // 4, n // 2, 3 * n // 4, n - 1})
                except TypeError:
                    fixed = False
                if fixed is False:
                    _FIXED[key] = False                # 长度不固定是这种属性本身的性质，记下来；固定的每次照样抽查
        if fixed:
            try:
                if p.type == "BOOLEAN":
                    buf = bytearray(n * width)
                else:
                    buf = array.array("f" if p.type == "FLOAT" else "i", [0]) * (n * width)
                coll.foreach_get(prop, buf)
                return (n, zlib.crc32(buf))
            except Exception:
                pass
    return [_sig_val(getattr(x, prop)) for x in coll]


def _props_sig(s):
    try:
        keys = [k for k in s.keys() if not k.startswith("rightofway_")]
    except Exception:
        return None
    return sorted((k, repr(s[k].to_dict() if hasattr(s[k], "to_dict") else
                           s[k].to_list() if hasattr(s[k], "to_list") else s[k])) for k in keys)


# --- 用到的别的数据块 -------------------------------------------------------------
def _capture(fn, *a):
    """算一条记录，同时记下它用到的别的数据块。"""
    global _DEPS
    _DEPS = {}
    try:
        rec = fn(*a)
    finally:
        deps, _DEPS = _DEPS, None
    return rec, deps


def _deps_of(deps, own):
    """只留种类和值，不留数据块本身。本地、没有单独追踪的数据块的内容：记下它静默的地方，之后照样核对。"""
    out = {}
    for u, (kind, val, idb) in deps.items():
        if u == own:
            continue
        if kind == "content" and not val:
            val = ["sig", _sig(idb)]
        out[u] = (kind, val)
    return out or None


def _stale(deps, idmap, dirty, in_dg, tracked, moved):
    """记录用到的别的数据块变了没有：内容（内嵌的节点树……）看回调；名字、引用每次直接比。"""
    if not deps:
        return False
    for u, (kind, val) in deps.items():
        if kind == "content":
            if u in dirty:
                return True
            if val is True:
                continue
            x = idmap.get(u)
            if x is None or u not in in_dg or val[1] is None or _sig(x) != val[1]:
                return True
            continue
        if kind == "ref" and u in tracked and u not in moved:
            continue                                  # 追踪着的对象、数据块按编号引用：编号没变，引用就没变
        x = idmap.get(u)
        if x is None:
            return True
        try:
            if (x.name if kind == "name" else _ref(x)) != val:
                return True
        except Exception:
            return True
    return False


def _dedupe_list(stamped):
    """_dedupe_data 的做法，用在已经列出来的数据块上。"""
    groups = {}
    for idb, _ in stamped:
        groups.setdefault(idb[ID_KEY], []).append(idb)
    for cid, group in groups.items():
        if len(group) > 1:
            keeper = next((d for d in group if d.get(UID_KEY) == getattr(d, "session_uid", None)), group[0])
            for d in group:
                if d is not keeper:
                    del d[ID_KEY]
    for idb, _ in stamped:
        if idb.get(ID_KEY):
            uid = getattr(idb, "session_uid", None)
            if uid is not None and idb.get(UID_KEY) != uid:
                idb[UID_KEY] = uid


# --- 扫描 -----------------------------------------------------------------------
def _scan(scene, prefix, force=(), sweep=True, full=False, test=False):
    """增量扫描。返回 (缓存, 现在的 {编号: 对象或数据块}, 这次变了的编号)。
    缓存的 recs 就是现在整个场景的记录（不带值和选中状态；选中的编号在 sel 里），c["new"] 是这次新盖章的编号。
    force：这些编号不管怎样都重算（许可单要保持的、刚恢复的）。
    sweep=False：上次扫描之后只有自己的代码改过（认回、恢复），不再把静默的地方挨个取一遍；不在 depsgraph 里的照样重算。
    full：全部重算（缓存作废、全量核对）。test：还没测过的类型先做自测（只在轮询时，不在执行前后）。"""
    st = _state()
    watching = _watching()
    vl = _view_layer(scene)
    dg = _flush(vl)
    key = (scene.session_uid, _DATA_UNITS)
    c = st.obs.get(key)
    if c is None:
        while len(st.obs) >= MAX_CACHES:
            st.obs.pop(min(st.obs, key=lambda k: st.obs[k]["used"]))
        c = st.obs[key] = _new_cache()
    c["used"] = time.time()
    _take_pending(st)
    in_dg = _dg_ids(dg) if dg is not None else None
    dgp = dg.as_pointer() if dg is not None else None
    if not watching or in_dg is None or c["n"] == 0 or c["reset"] != st.obs_reset or c["dg"] != dgp:
        full = True
    c["reset"], c["dg"] = st.obs_reset, dgp
    in_dg = in_dg or set()
    dirty, c["dirty"] = c["dirty"], set()
    if not sweep and not full:
        # 上次扫描之后只有自己的代码改过（认回、恢复）：它改的对象、数据块都在 force 里，删掉的看编号，
        # 引用了被换掉、删掉的东西的看 _stale。depsgraph 这时报的"更新"大多是结构变了（追加、删除、改指向）
        # 引起的整体重建，每个对象都会报一遍，不能当成真的改了（否则 AI 改过的对象要再算一遍）
        dirty = set()
    c["scans"] += 1
    # 1. 编号（和 ensure_ids 一样）：对象去重、盖章；数据块去重
    new_ids, olist = _ensure_obj_ids(scene, prefix)
    objs = {o.get(ID_KEY): o for o in olist}
    idmap = {o.session_uid: o for o in bpy.data.objects}
    stamped = []
    for cname in _data_collections():
        for idb in getattr(bpy.data, cname):
            try:
                idmap[idb.session_uid] = idb
                if (_DATA_UNITS and idb.library is None and not getattr(idb, "is_embedded_data", False)
                        and idb.get(ID_KEY)):
                    stamped.append((idb, cname))
            except Exception:
                continue
    for sc in bpy.data.scenes:
        idmap[sc.collection.session_uid] = sc.collection
    if stamped:
        _dedupe_list(stamped)
    tracked = set(c["uid"].values())
    moved = set()
    for cid, u in c["uid"].items():
        x = idmap.get(u)
        if x is None or x.get(ID_KEY) != cid:
            moved.add(u)
    # 2. 要重算的对象
    R = set(objs) if full else set()
    editing_data = set()
    for cid, o in objs.items():
        mode = o.mode
        if mode != "OBJECT" and _DATA_UNITS and o.data is not None and o.data.library is None:
            k = o.data.get(ID_KEY)
            if k:
                editing_data.add(k)                   # 编辑、雕刻……模式里的网格要同步出来才算数：每次重算
        if full or cid in R:
            continue
        u = o.session_uid
        if (c["uid"].get(cid) != u or u in dirty or u not in in_dg or mode != "OBJECT" or cid in force
                or _stale(c["deps"].get(cid), idmap, dirty, in_dg, tracked, moved)
                or (sweep and _sig_changed(c, cid, o))):
            R.add(cid)
    # 3. 全量时先给对象引用的、还没编号的数据块盖章（和 ensure_ids 一样）；增量时算对象的记录时边算边盖（第 4 步）
    made = []
    if _DATA_UNITS and full:
        new_ids += _stamp_refs(sorted(objs.values(), key=lambda o: o.name), prefix, made)
    datas = {}
    for idb, cname in stamped + [(x, _id_collection(x)) for x in made]:
        k = idb.get(ID_KEY)
        if k:
            datas[k] = (idb, cname)
    if test:
        _watch_pending(objs, datas)
    # 4. 重算对象（按名字的顺序，盖章的顺序和 ensure_ids 一样）、和缓存比、记进缓存
    global _STAMPING
    cache = {}
    n1 = c["n"] + 1
    changed = set()

    def commit(cid, x, rec, deps):
        old = c["recs"].get(cid)
        if old != rec:
            changed.add(cid)
            c["prev"][cid] = (c["rev"].get(cid), old)
            c["recs"][cid] = rec
            c["rev"][cid] = n1
            c["dead"].pop(cid, None)
        c["deps"][cid] = _deps_of(deps, x.session_uid)
        c["sig"][cid] = _sig(x)

    made2 = []
    _STAMPING = (prefix, new_ids, made2) if not full else None
    try:
        for cid in sorted(R, key=lambda k: objs[k].name):
            x = objs[cid]
            raws = {}
            rec, deps = _capture(_rec_obj, x, cache, c["raw"].get(cid), raws)
            c["raw"][cid] = raws
            commit(cid, x, rec, deps)
    finally:
        _STAMPING = None
    for idb in made2:
        datas[idb[ID_KEY]] = (idb, _id_collection(idb))
    # 5. 要重算的数据块
    for cid, (d, cname) in datas.items():
        u = d.session_uid
        old = c["recs"].get(cid)
        if (full or old is None or c["uid"].get(cid) != u or u in dirty or u not in in_dg or cid in force
                or cid in editing_data or old.get("users") != d.users or old.get("coll") != cname
                or _stale(c["deps"].get(cid), idmap, dirty, in_dg, tracked, moved)
                or (sweep and _sig_changed(c, cid, d))):
            rec, deps = _capture(_rec_data, d, cname, cache)
            commit(cid, d, rec, deps)
    xs = dict(objs)
    for cid, (d, _) in datas.items():
        xs[cid] = d
    for cid in [k for k in c["recs"] if k not in xs]:
        changed.add(cid)
        c["prev"][cid] = (c["rev"].pop(cid, None), c["recs"].pop(cid))
        c["dead"][cid] = n1
        c["deps"].pop(cid, None)
        c["sig"].pop(cid, None)
        c["raw"].pop(cid, None)
    c["uid"] = {cid: x.session_uid for cid, x in xs.items()}
    c["new"] = new_ids
    if changed:
        c["n"] = n1
        if len(c["dead"]) > MAX_DEAD:                 # 太旧的删除记录不留：更早的代号只能整份给
            for cid, r in sorted(c["dead"].items(), key=lambda kv: kv[1])[:len(c["dead"]) - MAX_DEAD // 2]:
                del c["dead"][cid]
                c["prev"].pop(cid, None)
                c["floor"] = max(c["floor"], r)
    c["sel"] = {cid for cid, o in objs.items() if _selected(o, vl)}
    types = frozenset(type(d).__name__ for d, _ in datas.values())
    if c["labels"] is None or types != c["types"]:
        c["types"] = types
        labels = face_labels()
        if labels != c["labels"]:
            c["labels"], c["labels_n"] = labels, c["n"]
    return c, xs, changed


RESULT_MAX = 20000


def _agent_result(ns):
    """AI 的代码留在 result 变量里的数据，转成 JSON 文字交回去；没有（或者不是 dict、是空的）返回 None。
    有的应用 MCP 服务器约定用这个变量交回数据而不是打印（Blender 官方的：把一个 dict 赋给 result）。
    序列化不了的东西用 repr 代替（和官方插件一样）；太长的只留开头。"""
    val = ns.get("result")
    if not isinstance(val, dict) or not val:
        return None
    try:
        text = json.dumps(val, ensure_ascii=False, default=repr)
    except Exception:
        text = repr(val)
    if len(text) > RESULT_MAX:
        text = text[:RESULT_MAX] + "…（共 %d 个字符，只显示开头）" % len(text)
    return text


def _emit(c, cid, old, xs):
    """交给会话的一条记录：带上选中状态，和 old（{面: 指纹}，None 表示带全部）不一样的面带上值。"""
    rec = dict(c["recs"][cid])
    if rec.get("kind") != "data":
        rec["selected"] = cid in c["sel"]
    x = xs.get(cid)
    if x is not None:
        _add_values(rec, x, old)
    return rec


def _since_ok(c, since):
    return (isinstance(since, (list, tuple)) and len(since) == 2 and since[0] == c["epoch"]
            and isinstance(since[1], int) and c["floor"] <= since[1] <= c["n"])


def _changed_since(c, since):
    """since 之后变了的编号、删掉的编号。since 对不上（别的缓存、太旧）返回 None。"""
    if not _since_ok(c, since):
        return None
    s = since[1]
    return ([cid for cid, r in c["rev"].items() if r > s],
            [cid for cid, r in c["dead"].items() if r > s and cid not in c["recs"]])


def _old_at(c, cid, s):
    """since 那一版时这条记录的面指纹：之后只变过一次时知道；不知道返回 None（调用方带上全部的值）。"""
    p = c["prev"].get(cid)
    if p is None or p[0] is None or p[1] is None or p[0] > s:
        return None
    return p[1]["aspects"]


def _delta_out(c, since, xs):
    """交给会话的观察：since 之后变了的记录（带变了的面的值）和删掉的编号；since 对不上就整份给。"""
    out = {"delta": True, "gen": [c["epoch"], c["n"]], "sel": sorted(c["sel"])}
    ch = _changed_since(c, since)
    if ch is None:
        out["full"] = True
        out["records"] = {cid: _emit(c, cid, None, xs) for cid in c["recs"]}
        out["labels"] = c["labels"]
        return out
    s = since[1]
    out["changed"] = {cid: _emit(c, cid, _old_at(c, cid, s), xs) for cid in ch[0]}
    out["deleted"] = sorted(ch[1])
    if c["labels_n"] > s:
        out["labels"] = c["labels"]
    return out


def _delta_vs(before, c, touched, xs):
    """和 before（执行前的记录）比：touched 里变了的记录（带变了的面的值）、删掉的编号。"""
    changed, deleted = {}, []
    for cid in touched:
        r, b = c["recs"].get(cid), before.get(cid)
        if r is None:
            if b is not None:
                deleted.append(cid)
        elif r != b:
            changed[cid] = _emit(c, cid, b["aspects"] if b else None, xs)
    return {"changed": changed, "deleted": sorted(deleted)}


def _verify(scene, c, prefix):
    """全量核对（兜底）：全部重算，和缓存比。不一样的就是增量漏掉的：照实记进缓存，报告出来。"""
    _, _, changed = _scan(scene, prefix, full=True)
    c["scans"] = 0
    missed = sorted(changed)
    if missed:
        _state().obs_missed.append({"time": time.time(), "ids": missed[:50], "n": len(missed)})
        del _state().obs_missed[:-20]
    return missed


# --- 自测：哪些改动 depsgraph 不通知（P4：测出来，不手写） -----------------------------
def _watch_pending(objs, datas):
    """场景里有、还没测过的类型，现在测。"""
    st = _state()
    need = {}
    if objs and "Object" not in st.watch:
        need["Object"] = list(objs.values())
    for d, _ in datas.values():
        k = type(d).__name__
        if k not in st.watch:
            need.setdefault(k, []).append(d)
    for k, cands in sorted(need.items()):
        st.watch[k] = _watch_test(k, cands, list(objs.values()))


def _watch_test(tkey, cands, users):
    """测一种数据块（对象，或者某一类数据块）哪些改动 depsgraph 不通知（design_v0.5.md 第 16 节）。
    在临时场景里放一份副本，把每个可写的值原样写回一次（值不变，但 Blender 照常走"改了属性"的那条路：
    有更新回调的会通知 depsgraph）。指纹里算进去的值（_TRACE 记下算指纹时读了哪些）写了却没通知的，就是"静默"的地方，
    以后每次扫描都把它取一遍（_sig）。自定义属性、改名、放进别的集合实际改一下副本（这几样不会改坏东西）。
    不改成别的值：通用地改值可能把 Blender 改崩（例如给灯光副本打开节点），自测不能冒这个险。
    写不了的面（空的、没有可写的值）整个面每次都取；只读、派生的（法线）跳过。
    数据块放不进 depsgraph（找不到用它的对象）：这一类每次都重算。副本、临时场景最后都删掉。"""
    st = _state()
    t0 = time.perf_counter()
    spec = {"paths": [], "silent": [], "untested": [], "derived": [], "volatile": False}
    is_obj = tkey == "Object"
    faces_fn = object_faces if is_obj else data_faces
    _take_pending(st)                                # 真实的更新先分给缓存，后面自测产生的更新不算数
    sc = bpy.data.scenes.new(PROBE_NAME + "_watch_" + uuid.uuid4().hex[:6])
    try:
        proto = cands[0]
        facets = list(faces_fn(proto, {}))
        if "[props]" not in facets and not is_obj:
            facets.append("[props]")
        upaths = {}
        groups = {}                                  # 候选（按指针）→ (候选, 用它的对象和路径, [(面, [路径])])
        for f in facets:
            cand = _pick(cands, f)
            up = None
            if not is_obj:
                for x in (cand, proto):
                    k = x.as_pointer()
                    if k not in upaths:
                        upaths[k] = _user_path(x, users)
                    if upaths[k] is not None:
                        cand, up = x, upaths[k]
                        break
                if up is None:
                    spec["volatile"] = True          # 找不到用它的对象：放不进 depsgraph，这一类每次都重算
                    return spec
            groups.setdefault(cand.as_pointer(), (cand, up, []))[2].append((f, _pert_paths(cand, f)))
        ref = max(cands[:500], key=_size)                 # 量取值快慢用最大的那个（只读）
        for cand, up, items in groups.values():
            res = _try_writes(is_obj, cand, up, [p for _, ps in items for p in ps], sc, faces_fn)
            for f, paths in items:
                tested = False
                for path in paths:
                    r = res.get(path)
                    if r is None:
                        continue
                    tested = True
                    if r == "silent":
                        q = ("#colls",) if path[-1] == "#link" else path
                        q = _cheaper_column(is_obj, cand, up, q, sc, ref) or q
                        spec["silent"].append(list(path) + (["→"] + list(q) if q != path else []))
                        if q not in spec["paths"]:
                            spec["paths"].append(q)
                if not tested:
                    if not _writable(cand, f):
                        spec["derived"].append(f)          # 只读、派生的（例如法线）：只会跟着别的地方变
                        continue
                    spec["untested"].append(f)             # 写不了（空的、没有可以写的值）：整个面每次都取
                    if (f,) not in spec["paths"]:
                        spec["paths"].append((f,))
    except Exception:
        traceback.print_exc()
        spec["volatile"] = True
    finally:
        _clear_trash([], sc)
        _take_pending(st)
    spec["seconds"] = round(time.perf_counter() - t0, 3)
    return spec


def _try_writes(is_obj, cand, up, paths, sc, faces_fn):
    """在一份副本上逐个写：{路径: None（写不了）| "irrelevant"（不算进指纹）| "notified" | "silent"}。
    先把值原样写回（不改值）；最后才做会改内容的三样（自定义属性、改名、放进别的集合）。"""
    global _DEPS, _TRACE
    st = _state()
    trash = []
    out = {}
    try:
        x2 = _place(is_obj, cand, up, sc, trash)
        vl = sc.view_layers[0]
        vl.update()
        _DEPS, _TRACE = {}, set()
        try:
            faces_fn(x2, {})
        finally:
            deps, incl = _DEPS, _TRACE
            _DEPS, _TRACE = None, None
        watched = {x2.session_uid} | {u for u, (k, v, _) in deps.items() if k == "content"}
        late = ("[props]", "#name", "#link")
        for path in sorted(paths, key=lambda q: q[-1] in late):
            try:
                owner = x2
                for step in path[:-1]:
                    owner = owner[0] if step == "*" else getattr(owner, step)
                    if owner is None:
                        break
                if owner is None:
                    continue
                leaf = path[-1]
                if len(path) > 1 and leaf not in ("#name", "#link"):
                    key = "#walked" if leaf == "[props]" else leaf
                    if (type(owner).__name__, key) not in incl:
                        out[path] = "irrelevant"     # 算指纹时没有读它：改了也不影响指纹
                        continue
                st.obs_pending.clear()
                if leaf == "[props]":
                    owner[_PROBE_PROP] = 1.5
                elif leaf == "#name":
                    owner.name = owner.name + "_rw"
                elif leaf == "#link":
                    coll = bpy.data.collections.new(PROBE_NAME + "_coll")
                    trash.append(coll)
                    sc.collection.children.link(coll)
                    coll.objects.link(owner)
                else:
                    p = owner.bl_rna.properties.get(leaf)
                    if p is None or p.is_readonly:
                        continue
                    setattr(owner, leaf, getattr(owner, leaf))      # 原样写回
                vl.update()
            except Exception:
                continue
            out[path] = "notified" if st.obs_pending & watched else "silent"
        return out
    finally:
        _clear_trash(trash, None)


def _cheaper_column(is_obj, cand, up, path, sc, ref):
    """静默的是大集合里一个数组属性的一列（例如网格每条边的两个顶点）：看看有没有别的列存的就是同一份数据、
    取起来更便宜（例如网格的属性层，一次整块拷出来）。在一份副本上把第一项的数组倒过来（只是换个顺序，
    数据仍然合法，不是改成别的值），哪一列跟着变了就是存着它的那一列；在最大的实例上量快慢，挑最快的。
    返回更便宜的那一列的路径，没有就返回 None。"""
    if len(path) != 3 or path[1] != "*":
        return None
    trash = []
    try:
        x2 = _place(is_obj, cand, up, sc, trash)
        coll = getattr(x2, path[0])
        if len(coll) <= BULK:
            return None
        p = coll[0].bl_rna.properties.get(path[2])
        if (p is None or p.is_readonly or p.type not in ("INT", "FLOAT")
                or (getattr(p, "array_length", 0) or 0) < 2):
            return None
        cands = [w for w in _witness_paths(x2) if w != path]
        before = [_try_sig(x2, w) for w in cands]
        v = list(getattr(coll[0], path[2]))
        if v == v[::-1]:
            return None
        setattr(coll[0], path[2], v[::-1])
        moved = [w for w, b in zip(cands, before) if _try_sig(x2, w) != b]
        if not moved:
            return None
        best = min(moved, key=lambda w: _cost(ref, w))
        return best if _cost(ref, best) < _cost(ref, path) else None
    except Exception:
        return None
    finally:
        _clear_trash(trash, None)


def _witness_paths(x):
    """可以代替的列：小集合（例如网格的属性层）里按名字取的每一项下面，大集合的每个数值属性。"""
    out = []
    for p in _content_props(x):
        if p.type != "COLLECTION":
            continue
        try:
            v = getattr(x, p.identifier)
        except Exception:
            continue
        if not len(v) or len(v) > BULK or isinstance(v[0], bpy.types.ID):
            continue
        for item in v:
            name = getattr(item, "name", None)
            if not isinstance(name, str) or v.get(name) is None:
                continue
            for sp in item.bl_rna.properties:
                if sp.type != "COLLECTION":
                    continue
                try:
                    sv = getattr(item, sp.identifier)
                except Exception:
                    continue
                if len(sv) > BULK and not isinstance(sv[0], bpy.types.ID):
                    for ssp in sv[0].bl_rna.properties:
                        if ssp.type in ("FLOAT", "INT", "BOOLEAN") and ssp.identifier != "rna_type":
                            out.append((p.identifier, "@" + name, sp.identifier, "*", ssp.identifier))
    return out


def _try_sig(x, path):
    try:
        return _sig_path(x, path, 0)
    except Exception as e:
        return "!" + type(e).__name__


def _cost(x, path):
    best = None
    for _ in range(3):
        t = time.perf_counter()
        _try_sig(x, path)
        d = time.perf_counter() - t
        best = d if best is None or d < best else best
    return best


def _clear_trash(trash, sc):
    for x in reversed(trash):
        try:
            if isinstance(x, bpy.types.Object):
                bpy.data.objects.remove(x, do_unlink=True)
            elif isinstance(x, bpy.types.Collection):
                bpy.data.collections.remove(x)
            else:
                getattr(bpy.data, _id_collection(x)).remove(x)
        except Exception:
            pass
    if sc is not None:
        try:
            bpy.data.scenes.remove(sc)
        except Exception:
            pass


def _size(x):
    me = x.data if isinstance(x, bpy.types.Object) else x
    try:
        return len(getattr(me, "vertices", None) or ())
    except Exception:
        return 0


def _pick(cands, f):
    """挑一个这个面不是空的、尽量小的（网格顶点少的）。"""
    best, bk = cands[0], None
    for x in cands[:500]:
        try:
            v = getattr(x, f) if f in x.bl_rna.properties else None
        except Exception:
            continue
        trivial = v is None or (isinstance(v, bpy.types.bpy_prop_collection) and len(v) == 0)
        k = (trivial, _size(x))
        if bk is None or k < bk:
            best, bk = x, k
    return best


def _user_path(x, users):
    """找一个用 x 的对象，和从对象到 x 的路径，例如 ("data",)、("material_slots", 0, "material")。"""
    ptr = x.as_pointer()
    try:
        direct = bpy.data.user_map(subset=[x]).get(x, set())
    except Exception:
        direct = set()
    first = [o for o in users if o in direct]
    rest = [m for m in direct if not isinstance(m, bpy.types.Object)]
    second = []
    if rest:
        try:
            um = bpy.data.user_map(subset=rest)
            near = set().union(*um.values()) if um else set()
            second = [o for o in users if o in near]
        except Exception:
            pass
    for o in first + second:
        for p in _content_props(o):
            pid = p.identifier
            try:
                v = getattr(o, pid)
            except Exception:
                continue
            if p.type == "POINTER":
                if v is None:
                    continue
                if isinstance(v, bpy.types.ID):
                    if v.as_pointer() == ptr and not p.is_readonly:
                        return o, (pid,)
                    continue
                for sp in v.bl_rna.properties:
                    if sp.type == "POINTER" and not sp.is_readonly:
                        try:
                            sv = getattr(v, sp.identifier)
                        except Exception:
                            continue
                        if isinstance(sv, bpy.types.ID) and sv.as_pointer() == ptr:
                            return o, (pid, sp.identifier)
            elif p.type == "COLLECTION":
                for i, item in enumerate(v):
                    if i > 16 or isinstance(item, bpy.types.ID):
                        break
                    for sp in item.bl_rna.properties:
                        if sp.type == "POINTER" and not sp.is_readonly:
                            try:
                                sv = getattr(item, sp.identifier)
                            except Exception:
                                continue
                            if isinstance(sv, bpy.types.ID) and sv.as_pointer() == ptr:
                                return o, (pid, i, sp.identifier)
    return None


def _place(is_obj, cand, up, sc, trash):
    """把 cand 的一份新副本放进临时场景（在 depsgraph 里）。副本去掉编号，不算追踪的东西；
    对象副本的数据块也复制一份（写它不会写到原来的网格上），临时盖一个章（和场景里一样单独成单元）。"""
    if is_obj:
        x2 = cand.copy()
        trash.append(x2)
        _unstamp(x2)
        if cand.data is not None:
            try:
                x2.data = cand.data.copy()
                trash.append(x2.data)
                _unstamp(x2.data)
                if cand.data.get(ID_KEY):
                    _stamp(x2.data, "probe-" + uuid.uuid4().hex[:8])
            except Exception:
                pass
        sc.collection.objects.link(x2)
        return x2
    user, steps = up
    x2 = cand.copy()
    trash.append(x2)
    _unstamp(x2)
    u2 = user.copy()
    trash.append(u2)
    _unstamp(u2)
    if steps[0] != "data" and user.data is not None:
        u2.data = user.data.copy()
        trash.append(u2.data)
        _unstamp(u2.data)
    owner = u2
    for s_ in steps[:-1]:
        owner = owner[s_] if isinstance(s_, int) else getattr(owner, s_)
    setattr(owner, steps[-1], x2)
    sc.collection.objects.link(u2)
    return x2


def _pert_paths(x, f):
    """面 f 上可以试着写的地方。'*' 表示集合的项（自测写第一项；每次扫描时取所有项）。"""
    if f == "users_collection":
        return [("#link",)]
    if f == "name":
        return [("#name",)]
    if f == "[props]":
        return [("[props]",)]
    p = x.bl_rna.properties.get(f)
    if p is None:
        return []
    try:
        v = getattr(x, f)
    except Exception:
        return []
    if p.type == "POINTER":
        if v is None:
            return []
        if isinstance(v, bpy.types.ID):
            out = [] if p.is_readonly else [(f,)]
            if getattr(v, "is_embedded_data", False):
                out += _sub_paths(v, (f,), 1)
            return out
        return _sub_paths(v, (f,), 1)
    if p.type == "COLLECTION":
        if len(v) == 0 or isinstance(v[0], bpy.types.ID):
            return []
        return _sub_paths(v[0], (f, "*"), 1)
    return [] if p.is_readonly else [(f,)]


def _sub_paths(s, prefix, depth):
    """结构 s 里可以试着写的地方：每个可写的值、自定义属性；指针、集合按算指纹的规则往下走。"""
    out = []
    try:
        s.keys()
        out.append(prefix + ("[props]",))
    except Exception:
        pass
    is_id = isinstance(s, bpy.types.ID)
    content = {p.identifier for p in _content_props(s)}
    for sp in s.bl_rna.properties:
        pid = sp.identifier
        if pid == "rna_type" or (is_id and (pid in ("name", "name_full") or pid in _id_bookkeeping())):
            continue
        if sp.type in ("POINTER", "COLLECTION") and pid not in content:
            continue
        if sp.type == "POINTER":
            try:
                sv = getattr(s, pid)
            except Exception:
                continue
            if sv is None:
                continue
            if isinstance(sv, bpy.types.ID):
                if getattr(sv, "is_embedded_data", False):
                    if depth < WATCH_DEPTH:
                        out += _sub_paths(sv, prefix + (pid,), depth + 1)
                elif not sp.is_readonly:
                    out.append(prefix + (pid,))
            elif depth < WATCH_DEPTH:
                out += _sub_paths(sv, prefix + (pid,), depth + 1)
        elif sp.type == "COLLECTION":
            if depth >= WATCH_DEPTH:
                continue
            try:
                sv = getattr(s, pid)
            except Exception:
                continue
            if len(sv) and not isinstance(sv[0], bpy.types.ID):
                out += _sub_paths(sv[0], prefix + (pid, "*"), depth + 1)
        elif not sp.is_readonly:
            out.append(prefix + (pid,))
    return out


def _writable(x, f):
    """面 f 下面有没有可以写的值（看 RNA 的定义，不看现在有没有内容）。没有的就是只读、派生的。"""
    if f in ("users_collection", "name", "[props]"):
        return True
    p = x.bl_rna.properties.get(f)
    return p is not None and _rna_writable(p, 0)


def _rna_writable(p, depth):
    if p.type not in ("POINTER", "COLLECTION"):
        return not p.is_readonly
    if p.type == "POINTER" and not p.is_readonly:
        return True
    t = getattr(p, "fixed_type", None)
    props = getattr(t, "properties", None) if t is not None else None
    if props is None or depth >= WATCH_DEPTH:
        return False
    for sp in props:
        if sp.identifier in ("rna_type", "id_data"):
            continue
        if sp.type in ("POINTER", "COLLECTION"):
            if _rna_writable(sp, depth + 1):
                return True
        elif not sp.is_readonly:
            return True
    return False


# ---------------------------------------------------------------------------
# 从另一个 .blend 换入对象（保护/恢复、合并都用它）
# ---------------------------------------------------------------------------
# 顺序有讲究：先处理网格等数据，再处理材质，这样被删掉的临时网格用过的材质也能被清理掉
_DEDUP_COLLECTIONS = ("meshes", "curves", "lights", "cameras", "materials", "node_groups", "images")


def _content_fp(idblock, cache):
    """去重用：内容相同的数据块合并成一个。网格还要比较它挂着的材质，否则合并后会用错材质。"""
    mats = ([[_ref(m), _id_content(m, cache) if m else None] for m in idblock.materials]
            if isinstance(idblock, (bpy.types.Mesh, bpy.types.Curve)) else [])
    return _md5([_id_content(idblock, cache), mats])


def _pointers():
    """追加前各类数据块的指针，_settle 用来找出新带进来的。方式一里是全部数据块集合。"""
    colls = set(_DEDUP_COLLECTIONS) | (set(_data_collections()) if _DATA_UNITS else set())
    return {c: set(x.as_pointer() for x in getattr(bpy.data, c)) for c in colls}


def _append(path, names):
    """从 path 追加指定名字的对象。返回 {文件里的名字: 新对象}、间接带进来的对象、追加前各类数据块的指针。"""
    before_objs = set(o.as_pointer() for o in bpy.data.objects)
    before = _pointers()
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        wanted = [n for n in names if n in src.objects]
        dst.objects = list(wanted)
    loaded = {n: o for n, o in zip(wanted, dst.objects) if o is not None}
    loaded_ptrs = set(o.as_pointer() for o in loaded.values())
    extras = [o for o in bpy.data.objects if o.as_pointer() not in before_objs and o.as_pointer() not in loaded_ptrs]
    return loaded, extras, before


def _settle(scene, extras, before, report, tidy=True):
    """处理追加带来的副作用：
    - 间接带进来的对象（例如父对象）：如果场景里有同编号的对象，就把引用改指向它，然后删掉副本；
      找不到的记为"悬空引用"。
    - 重复的材质、网格：内容相同就合并成一个，避免出现一堆 .001。"""
    for extra in extras:
        cid = extra.get(ID_KEY)
        canonical = _find(scene, cid, exclude={e.as_pointer() for e in extras}) if cid else None
        if canonical is not None:
            extra.user_remap(canonical)
        else:
            report.setdefault("dangling", []).append(extra.name)
        bpy.data.objects.remove(extra, do_unlink=True)
    if _DATA_UNITS:
        # 快照里带出来的数据块副本（带着同一个编号）：一律指回场景里现在的那一个。
        # 数据块自己的内容由它自己的单元管（先于对象恢复），对象这边只管"引用了哪个"。
        for coll in _data_collections():
            if coll not in before:
                continue
            pool = getattr(bpy.data, coll)
            current = {}
            for x in pool:
                if x.as_pointer() in before[coll] and x.get(ID_KEY):
                    current[x[ID_KEY]] = x
            for new in [x for x in pool if x.as_pointer() not in before[coll]]:
                sid = new.get(ID_KEY)
                if sid and sid in current:
                    new.user_remap(current[sid])
                    pool.remove(new)
    cache = {}
    for coll in _DEDUP_COLLECTIONS:
        pool = getattr(bpy.data, coll)
        for new in [x for x in pool if x.as_pointer() not in before[coll]]:
            if new.users == 0:
                pool.remove(new)
                continue
            for old in pool:
                if (old.as_pointer() in before[coll] and _base_name(old.name) == _base_name(new.name)
                        and old.get(ID_KEY) == new.get(ID_KEY)          # 单独追踪的数据块不和别的合并
                        and _content_fp(old, cache) == _content_fp(new, cache)):
                    new.user_remap(old)
                    pool.remove(new)
                    break
        # 被换下来、已经没人用的旧数据块删掉（存盘时本来也会丢掉），把新数据块的 .001 后缀去掉。
        # 只在合并文件时做；在人正在用的 Blender 里（方式一）不动人的孤立数据。
        if not tidy:
            continue
        for x in [x for x in pool if x.users == 0 and not x.use_fake_user]:
            pool.remove(x)
        for x in pool:
            base = _base_name(x.name)
            if base != x.name and base not in pool:
                x.name = base


def _link(scene, obj, collections):
    linked = False
    for cname in collections:
        coll = bpy.data.collections.get(cname)
        if cname == scene.collection.name:
            coll = scene.collection
        if coll is not None and obj.name not in coll.objects:
            coll.objects.link(obj)
            linked = True
    if not linked and not obj.users_collection:
        scene.collection.objects.link(obj)


def _set_collections(scene, obj, collections):
    wanted = set(collections)
    for coll in list(obj.users_collection):
        if coll.name not in wanted:
            coll.objects.unlink(obj)
    _link(scene, obj, collections)


def _put_in_place(scene, new, cid, name, collections, keep_old_as_candidate=False):
    """用 new 替换场景里编号为 cid 的对象（没有就新放进去）。替换时子对象、
    修改器里的引用都转到 new 上；所在集合按 collections 设置。
    keep_old_as_candidate=True 时，被替换下来的旧对象不删，放进候选集合。返回是否留了候选。"""
    existing = _find(scene, cid)
    new[ID_KEY] = cid
    uid = getattr(new, "session_uid", None)
    if uid is not None:
        new[UID_KEY] = uid
    kept = False
    if existing is not None:
        existing.user_remap(new)
        if keep_old_as_candidate:
            _put_candidate(scene, existing, cid, name)
            kept = True
        else:
            bpy.data.objects.remove(existing, do_unlink=True)
    _set_collections(scene, new, collections)
    new.name = name
    return kept


class CopyError(Exception):
    pass


def _plain(v):
    if hasattr(v, "copy") and not isinstance(v, (str, bpy.types.bpy_struct)):
        return v.copy()                                # Vector、Matrix、Euler……
    if isinstance(v, bpy.types.bpy_prop_array):
        return list(v)
    return v


def _copy_struct(dst, src, scene, depth=0):
    """把 src 里算作内容的属性逐个复制到 dst。能复制多少复制多少，最后由指纹核对。"""
    if depth > MAX_DEPTH or dst is None or src is None:
        return
    props = sorted(_content_props(dst), key=lambda p: (p.type != "ENUM", p.type in ("FLOAT", "INT")))
    for p in props:
        if p.identifier not in src.bl_rna.properties:
            continue
        try:
            _copy_value(dst, p, getattr(src, p.identifier), scene, depth)
        except Exception:
            pass
    try:
        for k in [k for k in dst.keys() if not k.startswith("rightofway_")]:
            del dst[k]
        for k in src.keys():
            if not k.startswith("rightofway_"):
                dst[k] = src[k]
    except Exception:
        pass


def _copy_value(dst, p, v, scene, depth):
    pid = p.identifier
    if p.type == "POINTER":
        if p.is_readonly:
            sub = getattr(dst, pid)
            if isinstance(sub, bpy.types.ID) and not getattr(sub, "is_embedded_data", False):
                return
            _copy_struct(sub, v, scene, depth + 1)
            return
        if isinstance(v, bpy.types.Object) and v.get(ID_KEY):
            v = _find(scene, v.get(ID_KEY)) or v       # 指向场景里同一个对象，而不是追加进来的副本
        setattr(dst, pid, v)
    elif p.type == "COLLECTION":
        _copy_collection(getattr(dst, pid), v, scene, depth + 1)
    else:
        setattr(dst, pid, _plain(v))


def _copy_collection(dcoll, scoll, scene, depth):
    if len(dcoll) == len(scoll):
        for d, s_ in zip(dcoll, scoll):
            _copy_struct(d, s_, scene, depth)
        return
    # 项数不同：按 Blender 集合常见的 new/remove/clear 接口重建；接口不认识就放弃，由调用方整个换回
    if not hasattr(dcoll, "new"):
        raise CopyError("集合不能重建")
    if hasattr(dcoll, "clear"):
        dcoll.clear()
    else:
        for x in list(dcoll):
            dcoll.remove(x)
    for s_ in scoll:
        made = None
        name, typ = getattr(s_, "name", None), getattr(s_, "type", None)
        for attempt in ((lambda: dcoll.new(name=name, type=typ)), (lambda: dcoll.new(name, typ)),
                        (lambda: dcoll.new(type=typ)), (lambda: dcoll.new(typ)),
                        (lambda: dcoll.new(name=name)), (lambda: dcoll.new())):
            try:
                made = attempt()
                break
            except Exception:
                continue
        if made is None:
            raise CopyError("集合项不能新建")
        _copy_struct(made, s_, scene, depth)


def _copy_face(scene, dst, face, src, src_rec):
    if face == "users_collection":
        _set_collections(scene, dst, src_rec.get("collections", []))
    elif face == "name":
        dst.name = src_rec["name"]
    elif face == "[props]":
        for k in [k for k in dst.keys() if not k.startswith("rightofway_")]:
            del dst[k]
        for k in src.keys():
            if not k.startswith("rightofway_"):
                dst[k] = src[k]
    else:
        p = dst.bl_rna.properties.get(face)
        if p is None:
            raise CopyError(face)
        _copy_value(dst, p, getattr(src, face), scene, 0)


_FACE_ORDER = {"data": 0}     # 先换数据块，它会连带改变别的面（例如材质槽），后面的面再按需要改回来


def apply_faces(scene, dst, want, faces_fn=None):
    """want = {面: (来源对象, 来源记录, 期望的指纹)}。
    先把和期望不同的面从各自的来源复制过来；再核对一遍，被连带改掉的面再复制一次。
    返回仍然对不上的面（调用方据此决定是否整个换回）。faces_fn：算面的指纹的函数（数据块用 data_faces）。"""
    faces_fn = faces_fn or object_faces

    def mismatched():
        now = faces_fn(dst, {})
        return [f for f, (_, _, fp) in want.items() if now.get(f) != fp]

    for _ in range(2):
        todo = mismatched()
        if not todo:
            return []
        for face in sorted(todo, key=lambda f: (_FACE_ORDER.get(f, 1), f == "name", f)):
            src, rec, _fp = want[face]
            try:
                _copy_face(scene, dst, face, src, rec)
            except Exception:
                pass
    return mismatched()


def _restore_data(scene, snap_path, before, after, full, partial, restored, merged, fallback, report):
    """恢复要保持的数据块，写回同一个数据块，不分叉：
    - 只有部分面要保持：把这些面从快照里的副本复制到现在的数据块上；
    - 整个要保持（或者按面复制没能还原）：现在的数据块的所有使用者改指向快照里的副本（user_remap），
      副本接过编号和名字，原来的删掉。所以任何时候都只有一个数据块带着这个编号，用它的对象全部跟着走。"""
    by_coll = {}
    for cid in list(full) + list(partial):
        by_coll.setdefault(before[cid]["coll"], []).append(cid)
    bef = _pointers()
    with bpy.data.libraries.load(snap_path, link=False) as (src, dst):
        for coll, cids in by_coll.items():
            avail = set(getattr(src, coll))
            setattr(dst, coll, [before[c]["name"] for c in cids if before[c]["name"] in avail])
    loaded = {}
    for coll, cids in by_coll.items():
        pool = getattr(bpy.data, coll)
        fresh = [x for x in pool if x.as_pointer() not in bef.get(coll, set())]
        for c in cids:
            loaded[c] = next((x for x in fresh if x.get(ID_KEY) == c), None)

    def replace(cid, tmp):
        cur, coll = _find_data(cid, exclude={tmp.as_pointer()})
        if cur is not None:
            cur.user_remap(tmp)
            getattr(bpy.data, coll).remove(cur)
        tmp[ID_KEY] = cid
        uid = getattr(tmp, "session_uid", None)
        if uid is not None:
            tmp[UID_KEY] = uid
        tmp.name = before[cid]["name"]
        restored.append(cid)

    for cid in full:
        tmp = loaded.get(cid)
        if tmp is not None:
            replace(cid, tmp)
    for cid, asp in partial.items():
        tmp = loaded.get(cid)
        if tmp is None:
            continue
        cur, coll = _find_data(cid, exclude={tmp.as_pointer()})
        if cur is None:
            replace(cid, tmp)
            continue
        ai_copy = cur.copy()                         # AI 的版本：被连带改掉的面从这里取回
        want = {}
        for face in before[cid]["aspects"]:
            if face in asp:
                want[face] = (tmp, before[cid], before[cid]["aspects"][face])
            elif face in after[cid]["aspects"]:
                want[face] = (ai_copy, after[cid], after[cid]["aspects"][face])
        left = apply_faces(scene, cur, want, faces_fn=data_faces)
        getattr(bpy.data, coll).remove(ai_copy)
        if not left:
            merged[cid] = {"restored": list(asp),
                           "kept": sorted(x for x in before[cid]["aspects"]
                                          if after[cid]["aspects"].get(x) != before[cid]["aspects"][x] and x not in asp)}
            getattr(bpy.data, coll).remove(tmp)
        else:                                        # 按面复制没能完全还原：整个换回
            replace(cid, tmp)
            fallback.append({"id": cid, "faces": left})
    _settle(scene, [], bef, report, tidy=False)


def _put_candidate(scene, new, cid, name):
    coll = bpy.data.collections.get(CANDIDATE_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(CANDIDATE_COLLECTION)
        scene.collection.children.link(coll)
        coll.hide_viewport = True
        coll.hide_render = True
    for old in list(coll.objects):
        if old.get(CANDIDATE_KEY) == cid:
            bpy.data.objects.remove(old, do_unlink=True)   # 只保留最新的候选
    if ID_KEY in new:
        del new[ID_KEY]
    new[CANDIDATE_KEY] = cid
    coll.objects.link(new)
    new.name = f"{name} [AI候选]"
    return new


# ---------------------------------------------------------------------------
# 方式一：同一份，实时
# ---------------------------------------------------------------------------
def poll(args):
    """args.known = {编号: {面: 指纹}}：只带回和它不一样的面的值；没有 known 时带回全部值。
    args.data_units：方式一里数据块单独作为单元。
    args.delta（只传变化，design_v0.5.md 第 16 节）：增量扫描，只带回 args.since 这个代号之后变了的记录；
    since 对不上（或者没给）就整份给（full）。verify=True 或者扫描次数到了：再做一次全量核对，漏掉的报在 missed 里。"""
    _set_data_units(args)
    scene = _scene(args)
    if args.get("delta") and _DATA_UNITS:
        prefix = args.get("prefix", "h-")
        c, xs, _ = _scan(scene, prefix, test=True)
        every = args.get("verify_every", VERIFY_EVERY)
        missed = _verify(scene, c, prefix) if args.get("verify") or (every and c["scans"] >= every) else []
        out = _delta_out(c, args.get("since"), xs)
        if missed:
            out["missed"] = missed
        out.update(time=time.time(), boot=_state().boot, requests=_take_requests())
        return out
    ensure_ids(scene, prefix=args.get("prefix", "h-"))
    known = args.get("known")
    return {"records": records(scene, values=known if known is not None else "all"),
            "time": time.time(), "labels": face_labels(), "boot": _state().boot, "requests": _take_requests()}


def _other_objects(scene):
    """场景以外的对象（名字 → 指纹）。用来发现 AI 改到了追踪范围以外的东西（R18：不能静默漏报）。"""
    inside = set(o.as_pointer() for o in scene.objects)
    cache, out = {}, {}
    for o in bpy.data.objects:
        if o.as_pointer() in inside or o.library is not None or o.get(CANDIDATE_KEY):
            continue
        out[o.name] = _fps(object_faces(o, cache))[1]
    return out


def _try_undo_push(message):
    """AI 执行完推一个撤销步，让人按 Ctrl+Z 时能单独撤掉这一段。无界面模式下没有窗口，会失败。"""
    try:
        wm = bpy.context.window_manager
        if not wm.windows:
            return False
        with bpy.context.temp_override(window=wm.windows[0]):
            bpy.ops.ed.undo_push(message=message)
        return True
    except Exception:
        return False


def _selection_state(scene, vl):
    """人的选中状态：按对象编号记（对象被整个换回后是一个新的 Python 对象，编号不变）。"""
    sel = {o.get(ID_KEY): _selected(o, vl) for o in _tracked(scene) if o.get(ID_KEY)}
    try:
        act = vl.objects.active if vl is not None else None
        active = act.get(ID_KEY) if act is not None else None
    except Exception:
        active = None
    return sel, active


def _restore_selection(scene, vl, state):
    sel, active = state
    for o in _tracked(scene):
        want = sel.get(o.get(ID_KEY), False)          # AI 新建的对象不选中
        try:
            if _selected(o, vl) != want:
                o.select_set(want, view_layer=vl) if vl is not None else o.select_set(want)
            if active is not None and o.get(ID_KEY) == active and vl is not None and vl.objects.active != o:
                vl.objects.active = o
        except Exception:
            continue


# ---------------------------------------------------------------------------
# 认回同一个对象（design_v0.5.md 12.4、12.5）。配对规则在 identity.py（bridge 把它放在这个文件前面一起发进来，
# 运行时用的是同一份），这里只照许可单做，不做别的判断。
# ---------------------------------------------------------------------------
PROBE_NAME = "RightOfWayProbe"


def probe(args):
    """连接时的自测（design_v0.5.md 第 4 节）。能做到什么不手写，而是测出来：
    - 应用给两个同名的东西起什么名字（运行时据此学出重名后缀）；
    - 在一个临时场景里，用和平时完全一样的 run_agent / begin_agent / finish_agent 试一遍：
      改掉的面能不能按面恢复、删掉的对象能不能恢复、两次调用之间的修改（不透明的工具调用）能不能恢复。
    临时场景和里面的东西最后都删掉，你的场景不受影响（文件会被标成"已修改"）。"""
    base = PROBE_NAME + "_" + uuid.uuid4().hex[:6]
    a = bpy.data.objects.new(base, None)
    b = bpy.data.objects.new(base, None)
    names = [a.name, b.name]
    bpy.data.objects.remove(a)
    bpy.data.objects.remove(b)
    # journal 2：执行前先记"开始了"、记得收到过的每张许可单（design_v0.5.md 14.8），"查不到任何记录"才说明没执行
    out = {"names": names, "identity": True, "transfer_ids": True, "notify": True, "atomic": True, "measured": True,
           "journal": 2, "requests": True, "unmatch": True, "boot": _state().boot,
           "delta": 1,     # 只传变化（design_v0.5.md 第 16 节）：增量扫描，按代号对齐；自测在第一次增量扫描时做（_watch_test）
           # 文档：哪个文件的哪个场景。账本落盘时按它对上（design_v0.5.md 14.3）；没存过盘的文件只在这次打开期间有效
           "document": (bpy.data.filepath or ("unsaved:" + _state().boot)) + "|" + _scene(args).name}
    out.update(_self_test(base))
    if args.get("delta") and args.get("data_units"):
        # 只传变化：测出这个场景里各类数据块哪些改动 depsgraph 不通知（_watch_test），顺便建好缓存
        _set_data_units(args)
        try:
            _scan(_scene(args), args.get("prefix", "h-"), test=True)
        except Exception:
            traceback.print_exc()
        out["watch"] = {k: {"paths": len(v["paths"]), "silent": len(v["silent"]), "untested": len(v["untested"]),
                            "volatile": v["volatile"], "seconds": v.get("seconds")}
                        for k, v in sorted(_state().watch.items())}
    return out


def _self_test(base):
    """改一个面、删掉对象、在 begin/finish 之间改，三种情况各试一次，看要保持的部分最后是不是和原来一样。"""
    saved = _DATA_UNITS
    sc = bpy.data.scenes.new(base)
    made = []
    result = {"restore_face": False, "restore_deleted": False, "around": False}
    try:
        def fresh():
            for o in list(sc.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            me = bpy.data.meshes.new(base + "_mesh")
            o = bpy.data.objects.new(base + "_obj", me)
            sc.collection.objects.link(o)
            made.append(me)
            common = {"scene": sc.name, "prefix": "p-", "watch_outside": False, "undo_push": False,
                      "restore_selection": False, "defer_if_editing": False}
            cid = next(iter(poll(common)["records"]))
            return o.name, cid, common

        def same(res, cid):
            return cid in res["after"] and res["after"][cid]["cfp"] == res["before"][cid]["cfp"]

        name, cid, common = fresh()
        move = f"o = bpy.data.objects[{name!r}]\no.location.x += 1\n"
        res = run_agent({**common, "code": move, "protected": {cid: ["location"]}})
        result["restore_face"] = same(res, cid)
        name, cid, common = fresh()
        res = run_agent({**common, "code": f"bpy.data.objects.remove(bpy.data.objects[{name!r}])",
                         "protected": {cid: ["*"]}})
        result["restore_deleted"] = same(res, cid)
        name, cid, common = fresh()
        b = begin_agent({**common, "protected": {cid: ["location"]}})
        bpy.data.objects[name].location.x += 1                # 两次调用之间的修改（代理转发的工具调用）
        res = finish_agent({"token": b["token"]})
        result["around"] = same(res, cid)
    except Exception:
        traceback.print_exc()
    finally:
        for o in list(sc.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.scenes.remove(sc)
        for me in list(bpy.data.meshes):
            if me.name.startswith(base) and me.users == 0:
                bpy.data.meshes.remove(me)
        _set_data_units({"data_units": saved})
    return result


def notify(args):
    """给人的提醒（违规、AI 反复改改不动的东西、认回核对不一致）：在 Blender 界面里弹出提示；没有界面时只打印。"""
    text = str((args or {}).get("text", ""))
    actions = list((args or {}).get("actions") or [])
    lines = []
    for para in text.splitlines() or [""]:
        while len(para) > 60:
            lines.append(para[:60])
            para = para[60:]
        lines.append(para)
    shown = False
    try:
        wm = bpy.context.window_manager
        if wm.windows and not bpy.app.background:    # 后台模式也有一个窗口对象，但没有界面：在那里弹菜单会让 Blender 崩溃
            buttons = actions and _ensure_operator()

            def draw(menu, _context):
                for line in lines:
                    menu.layout.label(text=line)
                for a in (actions if buttons else ()):   # 交还、不是同一个：人点了才算（AI 的代码改不了，见 run_agent）
                    op = menu.layout.operator("rightofway.request", text=str(a.get("label") or a.get("kind")))
                    op.kind, op.target = str(a.get("kind") or ""), str(a.get("id") or "")
                    op.permit, op.objname = str(a.get("permit") or ""), str(a.get("name") or "")
            with bpy.context.temp_override(window=wm.windows[0]):
                wm.popup_menu(draw, title="RightOfWay", icon="ERROR")
            shown = True
    except Exception:
        shown = False
    print("RightOfWay 提醒：" + text)
    return {"shown": shown}


def _row(x):
    if isinstance(x, bpy.types.Object):
        return {"name": x.name, "type": x.type, "parent": (x.parent.get(ID_KEY) if x.parent else None)}
    return {"name": x.name, "type": "data:" + type(x).__name__, "parent": None}


def _stamp(x, cid):
    x[ID_KEY] = cid
    uid = getattr(x, "session_uid", None)
    if uid is not None:
        x[UID_KEY] = uid


def _unstamp(x):
    for k in (ID_KEY, UID_KEY):
        if k in x:
            del x[k]


def _identity(scene, before, created, args):
    """认回同一个对象。三种旧对象和这次新建的对象配对（identity.match_identities：同一个父对象下从上往下，
    先比完整名字、再比去掉重名后缀的名字，类型相同，一对一，有歧义就不配）：
      gone    这次执行里 Agent 删掉的（数据块：从文件里删掉，或者执行前有对象用、执行后没有了）；
      rebind  Agent 之前想删、因为人改过而保留下来的（许可单的 rebind）；
      tomb    人删掉、这个 Agent 还没看到的（许可单的 no_recreate，墓碑）。
    配上的新对象接过旧编号，之后的保护步骤照常把人改过的面恢复到它身上：
      rebind、还留在文件里的 gone 数据块（没人用了）：引用旧的（子对象、修改器……）改指向新的，删掉旧的；
      tomb：新对象在恢复之后删掉（_remove_recreated）。
    去掉后缀才配上的，名字还给它（后缀只是因为和旧的重名，旧的已经不在了）。
    先配对象，再配数据块（删掉旧对象之后，它用的数据块才没人用）。
    返回 (交给运行时核对的 {"pairs", "kinds", "fresh"}, 要删掉的墓碑编号)。"""
    rule = args.get("reidentify") or {}
    pattern = rule.get("suffix")
    out = {"pairs": {}, "kinds": {}, "fresh": {}}
    tombs = []
    for phase in ("object", "data"):
        objs = {o.get(ID_KEY): o for o in _tracked(scene) if o.get(ID_KEY)}
        datas = {d.get(ID_KEY): (d, c) for d, c in _tracked_data()} if _DATA_UNITS else {}
        olds, kinds = {}, {}
        for cid, r in before.items():
            is_data = r.get("kind") == "data"
            if is_data != (phase == "data") or cid in out["pairs"]:
                continue
            row = {"name": r["name"], "type": r["type"], "parent": r.get("parent")}
            if is_data:
                d = datas.get(cid)
                if d is None or (r.get("users", 0) > 0 and d[0].users == 0):
                    olds[cid], kinds[cid] = row, "gone"
            elif cid not in objs:
                olds[cid], kinds[cid] = row, "gone"
        for cid in sorted(args.get("rebind") or {}):
            r = before.get(cid)
            if (r is not None and cid not in olds and (r.get("kind") == "data") == (phase == "data")
                    and (cid in objs or cid in datas)):
                olds[cid], kinds[cid] = {"name": r["name"], "type": r["type"], "parent": r.get("parent")}, "rebind"
        for cid, row in sorted((args.get("no_recreate") or {}).items()):   # 墓碑：对象、数据块各在自己那一轮
            if (cid not in before and cid not in objs and cid not in datas
                    and (row.get("kind") == "data") == (phase == "data")):
                olds[cid], kinds[cid] = ({"name": row.get("name"), "type": row.get("type"),
                                          "parent": row.get("parent")}, "tomb")
        fresh, made = {}, {}
        for cid in created:
            x = objs.get(cid) if phase == "object" else (datas.get(cid) or (None,))[0]
            if x is not None:
                fresh[cid], made[cid] = _row(x), x
        pairs = match_identities(olds, fresh, pattern) if olds and fresh else {}
        for old, (new, level) in sorted(pairs.items()):
            x, kind = made[new], kinds[old]
            pool = bpy.data.objects if phase == "object" else getattr(bpy.data, datas[new][1])
            if kind == "rebind" or (kind == "gone" and old in datas):
                # 保留下来的旧对象、没人用了的旧数据块：引用改指向新的，删掉旧的。一个编号只对应一个东西，
                # 旧的也不再占着名字（没人用的数据块存盘时 Blender 本来也会丢掉）
                k = objs[old] if phase == "object" else datas[old][0]
                if phase == "object":
                    for c in list(k.users_collection):
                        c.objects.unlink(k)             # 所在集合由新对象自己决定，不跟着换
                k.user_remap(x)                         # 子对象、修改器……原来引用旧对象的，改指向新对象
                (bpy.data.objects if phase == "object" else getattr(bpy.data, datas[old][1])).remove(k)
            _stamp(x, old)
            if kind == "tomb":
                tombs.append(old)
            elif level == "suffix":
                want = before[old]["name"]
                if x.name != want and pool.get(want) is None:
                    x.name = want
            out["pairs"][old] = [new, level]
            out["kinds"][old] = kind
            out["fresh"][new] = fresh[new]
    return out, tombs


def _remove_recreated(scene, tombs, created):
    """拦下"补回人删掉的对象"（design_v0.5.md 12.5）：删掉配上墓碑的新对象，
    以及这次新建、只给它用的数据块（删完之后没人用了的）。"""
    removed = []
    for cid in tombs:
        o = _find(scene, cid)
        if o is None:
            x, cname = _find_data(cid)              # 数据块的墓碑：删掉新建的那个（用它的对象，引用清空）
            if x is not None:
                getattr(bpy.data, cname).remove(x)
                removed.append(cid)
            continue
        refs = [d for d in _data_refs([o]) if d.get(ID_KEY) in created]
        bpy.data.objects.remove(o, do_unlink=True)
        removed.append(cid)
        for d in refs:
            if d.users == 0:
                x, cname = _find_data(d.get(ID_KEY))
                if x is not None:
                    getattr(bpy.data, cname).remove(x)
    return removed


def run_agent(args):
    """原子地执行 AI 的一段脚本。Blender 是单线程的，这个函数执行期间人不可能同时操作。

    这里只照运行时开的许可单执行，自己不判断哪些该保护（design_v0.5.md 第 2 节，P9）。

    args:
      code         AI 的脚本
      protected    许可单里要保持的部分 {编号: [面]}，"*" 表示整个对象
      keep_alive   许可单里不许删、但面可以改的对象（要保持的对象的祖先）：被删了就整个放回
      expected     运行时以为的执行前状态 {编号: 指纹}；和实际不一样（人刚改过、刚新建或删除了对象），
                   就不执行，返回 status "replan"，由运行时先记下人的修改、重开许可单
      expected_selection  运行时以为人选中的对象（"选中即占用"选项开启时才给）；不一样同样返回 "replan"
      known        这个 AI 上次看到的 {编号: {"fp", "aspects"}}：只用来决定带回哪些面的值
      reidentify   认回同一个对象的规则（许可单给的 {"rule", "suffix"}）：删掉又新建的同一个对象接过旧编号（_identity）
      rebind       许可单的 rebind：Agent 之前想删、因为人改过而保留下来的对象，又新建了同一个的，认成它
      no_recreate  许可单的墓碑：人删掉、这个 Agent 还没看到的对象，Agent 新建同一个的，恢复之后删掉
      granularity  "aspect"（默认，按面）或 "object"（整个对象）
      protect      False 表示对照组：不保护
      scene        场景名（可选）
    """
    pid = args.get("permit_id")
    state = _state()
    e = state.journal.get(pid) if pid else None
    if e is not None and e.get("status") == "done":   # 同一张许可单只执行一次：再发来就交回记下的结果（14.2）
        return dict(e["result"], replayed=True)
    _receive(pid)
    st = _begin_logged(pid, args)
    if "status" in st:
        st["requests"] = _take_requests()
        _journal_put(pid, {"status": "not_executed", "result": st})
        return st                                    # replan / deferred：没有执行
    # 真正执行之前先记"开始了"（14.8）：从这一刻起，查不到结果就不能说"没执行"
    _journal_put(pid, {"status": "started", "time": time.time()})
    requests_before = [dict(r) for r in state.requests]
    out = io.StringIO()
    error = None
    ns = {"bpy": bpy, "__name__": "__rightofway_agent__"}
    try:
        with contextlib.redirect_stdout(out):
            exec(args["code"], ns)
    except (Exception, SystemExit):                  # AI 的代码出错、或者调用了 exit()：只算它的代码出错，不能让 Blender 退出
        error = traceback.format_exc(limit=3)
    # 只有人能交还、说"不是同一个"：AI 的代码改了这些请求的，撤销并报告（14.4）
    forged = _state().requests != requests_before
    if forged:
        _state().requests[:] = requests_before
    res = _wrap_up(pid, st, error, out.getvalue(), "RightOfWay: AI 脚本")
    res["forged_release"] = forged
    res["agent_result"] = _agent_result(ns)
    res["requests"] = _take_requests()
    _journal_put(pid, {"status": "done", "result": res})
    return res


def _begin_logged(pid, args):
    """执行前的核对、快照出错：AI 的代码还没执行，日志记 not_executed（查回来就是"没执行"），再把错误抛出去。"""
    try:
        return _begin(args)
    except Exception:
        _journal_put(pid, {"status": "not_executed", "error": traceback.format_exc(limit=3), "result": {}})
        raise


def _wrap_up(pid, st, error, stdout, undo_message):
    """收尾：正常是 _finish；_finish 出错时按场景的实际状态交回（_actual），运行时照实记账（design_v0.5.md 14.8）。
    实际状态也交不回来：日志记 failed（执行了，结果交不回来），再把错误抛出去。"""
    try:
        return _finish(st, error, stdout, undo_message)
    except Exception:
        finish_error = traceback.format_exc(limit=4)
    try:
        return _actual(st, error, stdout, finish_error)
    except Exception:
        _journal_put(pid, {"status": "failed", "error": finish_error})
        raise


def _actual(st, error, stdout, finish_error):
    """收尾出错之后：不再恢复（恢复本身可能就是出错的那一步），只交回执行前和现在的实际状态。
    要保持、但没恢复成的部分，运行时按实际状态记为违规（P1）。执行前的快照文件不再需要，删掉。"""
    args, before = st["args"], st["before"]
    p = st.get("progress") or {}
    _set_data_units(args)
    scene = _scene(args)
    if "objects" in p:                               # 恢复到一半：从快照读进来、还没放进场景的副本清掉（尽力而为）
        try:
            in_scene = set(o.as_pointer() for o in scene.objects)
            for o in [o for o in bpy.data.objects if o.as_pointer() not in p["objects"] and o.as_pointer() not in in_scene]:
                bpy.data.objects.remove(o, do_unlink=True)
            for coll, ptrs in p["pointers"].items():
                pool = getattr(bpy.data, coll)
                for x in [x for x in pool if x.as_pointer() not in ptrs and x.users == 0]:
                    pool.remove(x)
        except Exception:
            pass
    if st.get("delta"):
        # 不知道收尾做到了哪一步：全部重算（不靠增量），和执行前比
        c, xs, _ = _scan(scene, "a-", full=True)
        ai_created = list(c["new"])
        final_out = _delta_vs(before, c, set(before) | set(c["recs"]), xs)
        states = {"delta": True, "gen": [c["epoch"], c["n"]], "raw": p.get("raw_out") or final_out,
                  "final": final_out, "sel": sorted(c["sel"]), "labels": c["labels"],
                  **({"pre": st["pre"]} if st.get("pre") else {})}
    else:
        ai_created = ensure_ids(scene, prefix="a-")
        final = records(scene, values={cid: r["aspects"] for cid, r in before.items()})
        states = {"before": before, "after_raw": p.get("raw") or final, "after": final, "labels": face_labels()}
    snap_path = st.get("snap_path")
    if snap_path and not p.get("undo"):
        try:
            os.remove(snap_path)
        except OSError:
            pass
    return {
        "status": "ok", **states,
        "protected": {k: sorted(v) for k, v in st["protected"].items()}, "selected": st["selected"],
        "restored": list(p.get("restored") or []), "merged": dict(p.get("merged") or {}), "fallback": [],
        "inexact": [], "renamed": [], "dangling": [], "candidates": [], "outside": {},
        "identity": p.get("identity") or {}, "recreated": list(p.get("recreated") or []),
        "ai_created": sorted(set(p.get("ai_created") or []) | set(ai_created)), "error": error,
        "finish_error": finish_error, "stdout": stdout[-4000:], "undo_pushed": False,
        "seconds": round(time.perf_counter() - st["t0"], 4),
    }


_STATE = None


def _state():
    """跨调用的状态。每次调用都在新的命名空间里执行，所以放在 sys.modules 里
    （bpy.app.driver_namespace 也能跨调用，但 pip 装的 bpy 退出时会因此卡住）：
      pending   begin_agent 和 finish_agent 之间的状态；
      journal   按许可单编号记的执行结果（design_v0.5.md 14.2、14.8）：started（执行前就记）、begun、done、
                failed（执行了、结果交不回来）、not_executed；结果没收到时查回来，同一张许可单只执行一次；
      seen      这次启动以来收到过的许可单编号（结果被挤出日志之后，也知道收到过、不能说没执行）；
      boot      这个 Blender 进程的启动编号：变了说明 Blender 重新打开过，记的结果都没了；
      requests  人在 RightOfWay 提醒里点的按钮（交还、不是同一个，14.4、14.5），随下一次结果交回；
      undo      认回的撤销材料（14.5）：许可单编号 → {旧编号: 快照文件、AI 版本的副本……}；
      obs       增量观察的缓存（design_v0.5.md 第 16 节）：(场景, 数据块是否成单元) → 记录、代号、用到的别的数据块……；
      obs_pending  depsgraph 回调记下的、还没分给缓存的"脏"数据块（session_uid）；obs_reset 变了说明缓存作废（撤销、重做）；
      obs_handlers 注册的回调（只在运行期间，不进文件）；watch  自测测出的每种数据块 depsgraph 不通知的地方；
      obs_missed  全量核对发现增量漏掉的（最近 20 次）。"""
    global _STATE
    import sys
    mod = sys.modules.get("_rightofway_state")
    if mod is not None and mod is _STATE:
        return mod                                     # 已经初始化过（每次扫描对每个对象都要用到，要快）
    import types
    if mod is None:
        mod = sys.modules["_rightofway_state"] = types.ModuleType("_rightofway_state")
    for key, make in (("pending", dict), ("journal", dict), ("seen", dict), ("requests", list), ("undo", dict),
                      ("obs", dict), ("obs_pending", set), ("watch", dict), ("obs_missed", list)):
        if not hasattr(mod, key):
            setattr(mod, key, make())
    for key, val in (("obs_reset", 0), ("obs_handlers", None), ("obs_atexit", False)):
        if not hasattr(mod, key):
            setattr(mod, key, val)
    if not hasattr(mod, "boot"):
        mod.boot = uuid.uuid4().hex[:12]
    _STATE = mod
    return mod


def _pending():
    return _state().pending


def _journal_put(pid, entry):
    """记一条。超过上限时先挤掉已经结束的（done、not_executed）；开始了、还没交回结果的留着。"""
    if not pid:
        return
    j = _state().journal
    j[pid] = entry
    while len(j) > 64:
        done = [k for k, v in j.items() if v.get("status") in ("done", "not_executed")]
        j.pop(done[0] if done else next(iter(j)))


def _receive(pid):
    """收到一张许可单：同一张只执行一次（日志里有，或者收到过、结果已经被挤出日志），记下收到过（14.8）。"""
    if not pid:
        return
    st = _state()
    if pid in st.journal or pid in st.seen:
        raise RuntimeError(f"许可单 {pid} 已经用过（{(st.journal.get(pid) or {}).get('status', '结果已不在日志里')}）")
    st.seen[pid] = True
    while len(st.seen) > 4096:
        st.seen.pop(next(iter(st.seen)))


def _take_requests():
    st = _state()
    out, st.requests = list(st.requests), []
    return out


def result(args):
    """查回一次执行的结果（design_v0.5.md 14.2、14.8）。Blender 重新打开过（boot 变了）就没有了。
    seen：这次启动以来收到过这张许可单（结果可能已经被挤出日志）。"""
    pid = (args or {}).get("permit_id") or ""
    return {"boot": _state().boot, "entry": _state().journal.get(pid), "seen": pid in _state().seen}


def _ensure_operator():
    """注册 RightOfWay 提醒里的按钮背后的操作（只注册一次）：人点了，就把请求记在 _state().requests 里。
    只用 Blender 的脚本接口注册，不改 Blender 和插件（P3），不存进文件。只在有界面时注册（无界面的 Blender
    没有人点按钮；pip 装的 bpy 注册了类，退出时会卡住）。属性直接写进 __annotations__，不依赖注解的求值方式。"""
    if getattr(bpy.types, "RIGHTOFWAY_OT_request", None) is not None:
        return True
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None or not wm.windows:
        return False

    def execute(self, context):
        _state().requests.append({"kind": self.kind, "id": self.target, "permit": self.permit or None,
                                  "name": self.objname, "time": time.time()})
        self.report({"INFO"}, "RightOfWay：已记下")
        return {"FINISHED"}
    cls = type("RIGHTOFWAY_OT_request", (bpy.types.Operator,), {
        "__doc__": "RightOfWay 提醒里的按钮：交还给 AI，或者说明不是同一个对象",
        "bl_idname": "rightofway.request", "bl_label": "RightOfWay", "bl_options": {"INTERNAL"},
        "__annotations__": {"kind": bpy.props.StringProperty(), "target": bpy.props.StringProperty(),
                            "permit": bpy.props.StringProperty(), "objname": bpy.props.StringProperty()},
        "execute": execute})
    bpy.utils.register_class(cls)
    return True

def begin_agent(args):
    """把一次不是脚本的修改（例如 MCP 代理转发给应用 MCP 服务器的类型化工具调用）包起来：前一半。
    和 run_agent 一样核对、快照，但不执行代码；返回 {"status": "begun", "token"}，之后调用 finish_agent。
    两次调用之间应用里发生的一切都算这个 Agent 做的（不是原子的；代理在两次调用之间只做那一次工具调用）。"""
    pid = args.get("permit_id")
    _receive(pid)
    st = _begin_logged(pid, args)
    if "status" in st:
        st["requests"] = _take_requests()
        _journal_put(pid, {"status": "not_executed", "result": st})
        return st
    token = uuid.uuid4().hex
    _pending()[token] = st
    _journal_put(pid, {"status": "begun", "token": token})     # 返回之后的变化都算这个 Agent 的（和 started 一样）
    return {"status": "begun", "token": token}


def finish_agent(args):
    """后一半：和 run_agent 执行完代码之后一样，认回、恢复、核对，返回同样的结果。"""
    st = _pending().pop(args["token"], None)
    if st is None:                                   # 开始了，收尾用的状态却没了：执行了，结果交不回来（14.8）
        j = _state().journal
        pid = next((k for k, v in j.items() if v.get("token") == args["token"]), None)
        if pid and j[pid].get("status") == "begun":
            _journal_put(pid, {"status": "failed", "error": "找不到 begin_agent 的状态"})
        raise RuntimeError("找不到 begin_agent 的状态（Blender 重启过，或者已经 finish 过）")
    pid = st["args"].get("permit_id")
    res = _wrap_up(pid, st, args.get("error"), "", "RightOfWay: AI 工具")
    res["requests"] = _take_requests()
    _journal_put(pid, {"status": "done", "result": res})
    return res


def _begin(args):
    """执行前：盖章、列对象、核对和运行时以为的一样、快照要保持的部分。返回状态 dict；不执行时返回带 status 的结果。"""
    t0 = time.perf_counter()
    _set_data_units(args)
    scene = _scene(args)
    delta = bool(args.get("delta")) and _DATA_UNITS
    if delta:
        # 只传变化（design_v0.5.md 第 16 节）：增量扫描；许可单要保持的部分不管怎样都重算（I2 不靠增量）
        force = set(args.get("protected") or {}) | set(args.get("keep_alive") or [])
        c, xs, _ = _scan(scene, args.get("prefix", "h-"), force=force)
        before = dict(c["recs"])                     # 执行前的记录（不带值、选中状态）：恢复、认回都按它
        gen0 = c["n"]
        selected = sorted(c["sel"])
    else:
        ensure_ids(scene, prefix=args.get("prefix", "h-"))
        known = args.get("known", {})
        before = records(scene, values={cid: k["aspects"] for cid, k in known.items()})
    editing = sorted(cid for cid, r in before.items() if r["editing"])
    if editing and args.get("defer_if_editing", True):
        return {"status": "deferred", "reason": "edit_mode", "editing": editing,
                "before": {k: before[k] for k in editing} if delta else before}
    if not delta:
        selected = sorted(cid for cid, r in before.items() if r["selected"])
    expected = args.get("expected")
    pre = None
    if delta:
        # 运行时以为的执行前状态就是它对齐到的代号（since）：这之后有变化（人刚改过），不执行，把变化交回去
        moved = _changed_since(c, args.get("since"))
        sel = args.get("expected_selection")
        if not args.get("check", True):              # 对照组：不核对，这些变化随结果一起交回（pre）
            if moved is None or moved[0] or moved[1]:
                pre = _delta_out(c, args.get("since"), xs)
        elif (moved is None or moved[0] or moved[1] or (sel is not None and sorted(sel) != selected)
                or _state().requests):
            out = _delta_out(c, args.get("since"), xs)
            out.update(status="replan", selected=selected)
            return out
    elif expected is not None:
        changed = sorted((set(before) ^ set(expected))
                         | {cid for cid in before if cid in expected and before[cid]["fp"] != expected[cid]})
        sel = args.get("expected_selection")
        # 人刚在提醒里点了按钮（交还、不是同一个）也算人的新决定：先交回去，运行时照着重开许可单（14.4）
        if changed or (sel is not None and sorted(sel) != selected) or _state().requests:
            return {"status": "replan", "changed": changed, "before": before, "selected": selected,
                    "labels": face_labels()}

    protected = {cid: set(v) for cid, v in args.get("protected", {}).items()}
    protected = {cid: a for cid, a in protected.items() if cid in before and a}
    keep_alive = [c for c in args.get("keep_alive", []) if c in before and c not in protected]
    do_protect = args.get("protect", True)
    snap_path = None
    if (protected or keep_alive) and do_protect:
        snap_path = os.path.join(tempfile.gettempdir(), f"rightofway_snap_{uuid.uuid4().hex[:8]}.blend")
        ids = set(o for o in _tracked(scene) if o.get(ID_KEY) in protected or o.get(ID_KEY) in keep_alive)
        if _DATA_UNITS:
            ids |= set(d for d, _ in _tracked_data() if d.get(ID_KEY) in protected)
        bpy.data.libraries.write(snap_path, ids, fake_user=False)
    outside_before = _other_objects(scene) if args.get("watch_outside", True) else None
    vl = _view_layer(scene)
    sel_state = _selection_state(scene, vl)

    return {"t0": t0, "args": args, "before": before, "selected": selected, "protected": protected,
            "keep_alive": keep_alive, "do_protect": do_protect, "snap_path": snap_path,
            "outside_before": outside_before, "sel_state": sel_state, "delta": delta,
            "gen0": gen0 if delta else None, "pre": pre}


def _finish(st, error, stdout, undo_message):
    """执行后：认回、恢复要保持的部分、核对，返回交给运行时的结果。"""
    args, before, selected, protected = st["args"], st["before"], st["selected"], st["protected"]
    keep_alive, do_protect, snap_path = st["keep_alive"], st["do_protect"], st["snap_path"]
    outside_before, sel_state, t0 = st["outside_before"], st["sel_state"], st["t0"]
    _set_data_units(args)
    scene = _scene(args)
    vl = _view_layer(scene)
    p = st["progress"] = {}                          # 做到哪一步了：收尾出错时 _actual 用（14.8）
    delta = st.get("delta")
    force = set(protected) | set(keep_alive)
    if delta:
        # 只重算 AI 改脏的（加上要保持的）；新建的照常盖章（a-）
        c, xs, touched = _scan(scene, "a-", force=force)
        ai_created = p["ai_created"] = list(c["new"])
    else:
        ai_created = p["ai_created"] = ensure_ids(scene, prefix="a-")
    identity, tombs = ({}, [])
    if args.get("reidentify") and do_protect:
        identity, tombs = _identity(scene, before, ai_created, args)
        p["identity"] = identity
    taken = {new for new, _ in identity.get("pairs", {}).values()}
    ai_created = [c for c in ai_created if c not in taken]
    # 认回的撤销材料（design_v0.5.md 14.5）：推断带上了要保持的部分的对象，把 AI 新建的那个（恢复之前的样子）
    # 写进一个临时文件，执行前的快照文件也留着；人说"不是同一个"时拆回两个（unmatch）。都不进你的文件
    undo = {}
    pid = args.get("permit_id")
    if pid and snap_path and identity.get("kinds"):
        keep_objs = []
        for old, kind in identity["kinds"].items():
            x = _find(scene, old)
            if kind in ("gone", "rebind") and x is not None and (old in protected or old in keep_alive):
                undo[old] = {"ai_name": x.name, "old_name": before[old]["name"],
                             "collections": before[old]["collections"]}
                keep_objs.append(x)
        if keep_objs:
            ai_path = os.path.join(tempfile.gettempdir(), f"rightofway_undo_{uuid.uuid4().hex[:8]}.blend")
            bpy.data.libraries.write(ai_path, set(keep_objs), fake_user=False)
            for m in undo.values():
                m["ai_path"] = ai_path
            p["undo"] = True                         # 快照文件拆开时还要用，出错了也不删
    before_faces = {cid: r["aspects"] for cid, r in before.items()} if not delta else None
    if delta:
        # 认回只改了编号（盖章、去掉旧的、改指向）：编号变了的、删掉的扫描自己看得出来，不用再把静默的地方取一遍
        c, xs, t2 = _scan(scene, "a-", force=set(identity.get("pairs") or ()), sweep=False)
        touched |= t2
        after = p["raw"] = dict(c["recs"])
        raw_out = p["raw_out"] = _delta_vs(before, c, touched, xs)
    else:
        after = p["raw"] = records(scene, values=before_faces)

    # 哪些要整个换回，哪些只把冲突的面换回（数据块和对象分开处理，数据块先恢复）
    full, partial, data_full, data_partial = [], {}, [], {}
    for cid, asp in sorted(protected.items()):
        b, a = before[cid], after.get(cid)
        is_data = b.get("kind") == "data"
        if a is None:
            (data_full if is_data else full).append(cid)   # AI 删掉了受保护的对象或数据块
            continue
        changed = ({x for x in b["aspects"] if a["aspects"].get(x) != b["aspects"][x]}
                   | (set(a["aspects"]) - set(b["aspects"])))
        conflict = changed if "*" in asp else changed & asp
        if not conflict:
            continue                                # AI 只改了人没碰过的面：照常生效
        if conflict == changed:
            (data_full if is_data else full).append(cid)
        else:
            (data_partial if is_data else partial)[cid] = sorted(conflict)
    for cid in keep_alive:                          # 祖先：不许删，面照样可以改（被删了就整个放回）
        if cid not in after:
            full.append(cid)

    restored, merged, candidates, fallback, report = [], {}, [], [], {}
    p["restored"], p["merged"] = restored, merged
    # 恢复开始前已有的对象、数据块：恢复到一半出错时，_actual 据此清掉从快照里读进来、还没放进场景的副本
    p["objects"], p["pointers"] = set(o.as_pointer() for o in bpy.data.objects), _pointers()
    keep = args.get("keep_candidates", False)
    if snap_path and (data_full or data_partial):
        _restore_data(scene, snap_path, before, after, data_full, data_partial, restored, merged, fallback, report)
    if snap_path and (full or partial):
        loaded, extras, bef = _append(snap_path, [before[c]["name"] for c in full + list(partial)])
        for cid in full:
            obj = loaded[before[cid]["name"]]
            if _put_in_place(scene, obj, cid, before[cid]["name"], before[cid]["collections"],
                             keep_old_as_candidate=keep):
                candidates.append(cid)
            restored.append(cid)
        for cid, asp in partial.items():
            tmp, cur = loaded[before[cid]["name"]], _find(scene, cid)
            ai_copy = cur.copy()                     # AI 的版本：保留下来的面从这里取
            if keep:
                cand = cur.copy()
                if cur.data is not None:
                    cand.data = cur.data.copy()
                _put_candidate(scene, cand, cid, before[cid]["name"])
                candidates.append(cid)
            want = {}
            for face in before[cid]["aspects"]:
                if face in asp:
                    want[face] = (tmp, before[cid], before[cid]["aspects"][face])
                else:
                    want[face] = (ai_copy, after[cid], after[cid]["aspects"][face])
            left = apply_faces(scene, cur, want)
            bpy.data.objects.remove(ai_copy, do_unlink=True)
            if not left:
                merged[cid] = {"restored": asp,
                               "kept": sorted(x for x in before[cid]["aspects"]
                                              if after[cid]["aspects"][x] != before[cid]["aspects"][x]
                                              and x not in asp)}
                bpy.data.objects.remove(tmp, do_unlink=True)
            else:                                    # 按面复制没能完全还原：退回到整个换回
                _put_in_place(scene, tmp, cid, before[cid]["name"], before[cid]["collections"])
                restored.append(cid)
                fallback.append({"id": cid, "faces": left})
        _settle(scene, extras, bef, report, tidy=False)
    if snap_path and not undo:
        try:
            os.remove(snap_path)
        except OSError:
            pass
    recreated = p["recreated"] = _remove_recreated(scene, tombs, set(ai_created)) if tombs else []

    if do_protect and args.get("restore_selection", True):
        _restore_selection(scene, vl, sel_state)     # 选中状态是人的界面状态，AI 的脚本改了就还原
    if delta:
        # 恢复之后：只重算恢复了的（加上编号变了的、删掉的、引用了被换掉的东西的、不在 depsgraph 里的）
        c, xs, t3 = _scan(scene, "a-", force=set(restored) | set(merged) | set(recreated), sweep=False)
        touched |= t3
        final = c["recs"]
    else:
        final = records(scene, values=before_faces)
    if undo:
        for old, m in undo.items():
            m["final_fp"] = (final.get(old) or {}).get("fp")
        _undo_put(pid, {"snap": snap_path, "items": undo})
    inexact = [cid for cid in restored if final.get(cid, {}).get("cfp") != before[cid]["cfp"]]
    renamed = [cid for cid in restored if cid not in inexact and final[cid]["name"] != before[cid]["name"]]
    outside = {}
    if outside_before is not None:
        outside_after = _other_objects(scene)
        outside = {"created": sorted(set(outside_after) - set(outside_before)),
                   "deleted": sorted(set(outside_before) - set(outside_after)),
                   "modified": sorted(n for n in set(outside_before) & set(outside_after)
                                      if outside_before[n] != outside_after[n])}
    undo_pushed = _try_undo_push(undo_message) if args.get("undo_push", True) else False
    if delta:
        # 只传变化：执行前就是运行时对齐到的那一版（执行前已经核对过），之后两份只带和执行前不一样的记录
        states = {"delta": True, "gen": [c["epoch"], c["n"]], "raw": raw_out,
                  "final": _delta_vs(before, c, touched, xs), "sel": sorted(c["sel"])}
        if c["labels_n"] > st["gen0"]:
            states["labels"] = c["labels"]
        if st.get("pre"):
            states["pre"] = st["pre"]
    else:
        states = {"before": before, "after_raw": after, "after": final, "labels": face_labels()}
    return {
        "status": "ok", **states,
        "protected": {k: sorted(v) for k, v in protected.items()},
        "selected": selected,
        "restored": restored, "merged": merged, "fallback": fallback,
        "inexact": inexact, "renamed": renamed, "dangling": report.get("dangling", []),
        "candidates": candidates, "outside": outside, "identity": identity, "recreated": recreated,
        "ai_created": ai_created, "error": error, "stdout": stdout[-4000:],
        "undo_pushed": undo_pushed, "seconds": round(time.perf_counter() - t0, 4),
    }


def _undo_put(pid, entry):
    u = _state().undo
    u[pid] = entry
    while len(u) > 8:                                # 只留最近几次：旧的快照文件和副本删掉
        _undo_drop(u.pop(next(iter(u))))


def _undo_drop(entry):
    paths = {entry.get("snap")} | {m.get("ai_path") for m in entry.get("items", {}).values()}
    for path in paths - {None}:
        try:
            os.remove(path)
        except OSError:
            pass


def _id_collection(idb):
    for cname in _data_collections():
        pool = getattr(bpy.data, cname, None)
        if pool is not None and idb.name in pool and pool[idb.name] == idb:
            return cname
    return "meshes"


def unmatch(args):
    """人说"不是同一个"（design_v0.5.md 14.5）：把一次认回拆开。原来的对象（旧编号）从执行前的快照放回；
    AI 新建的那个（恢复之前的样子）放回场景，换一个新编号。只给这个对象用的数据块（例如它自己的网格）跟着
    原来的对象回去，AI 那个用自己的一份；共用的（材质）还是共用。只拆这一个对象，子对象仍然挂在原来的对象下。
    之后又改过的，不自动拆。"""
    _set_data_units(args)
    scene = _scene(args)
    pid, old = args.get("permit_id"), args.get("old")
    entry = _state().undo.get(pid) or {}
    item = (entry.get("items") or {}).get(old)
    if (item is None or not entry.get("snap") or not os.path.exists(entry["snap"])
            or not os.path.exists(item.get("ai_path") or "")):
        return {"status": "unavailable"}
    delta = bool(args.get("delta")) and _DATA_UNITS
    if delta:                                        # 只传变化：先交回运行时还没看到的变化（pre），再交回这次拆开改了的
        c, xs, _ = _scan(scene, args.get("prefix", "h-"))
        pre = _delta_out(c, args.get("since"), xs)
        cur = dict(c["recs"])
    else:
        cur = records(scene, values="all")
    x = _find(scene, old)
    if old not in cur or x is None or cur[old]["fp"] != item.get("final_fp"):
        return {"status": "changed", **({"pre": pre} if delta else {})}
    own = [d for d in _data_refs([x]) if d.users == 1]          # 只给这个对象用的数据块
    own_ids = {d.get(ID_KEY) for d in own if d.get(ID_KEY)}
    # 1. 原来的对象：从快照放回，替换现在这个（引用转过去）；它私有的数据块用快照里的那份
    loaded, extras, bef = _append(entry["snap"], [item["old_name"]])
    restored = loaded.get(item["old_name"])
    if restored is None:
        return {"status": "unavailable"}
    _put_in_place(scene, restored, old, item["old_name"], item["collections"])
    for d in own:
        if d.users == 0:
            getattr(bpy.data, _id_collection(d)).remove(d)
    _settle(scene, extras, bef, {}, tidy=False)
    # 2. AI 新建的那个：从撤销文件放回，换新编号；它私有的数据块是新的一份（去掉旧编号），共用的照旧共用
    loaded2, extras2, bef2 = _append(item["ai_path"], [item["ai_name"]])
    ai = loaded2.get(item["ai_name"])
    if ai is None:
        return {"status": "unavailable"}
    for cname in _data_collections():
        for d in getattr(bpy.data, cname, ()):
            if cname in bef2 and d.as_pointer() not in bef2[cname] and d.get(ID_KEY) in own_ids:
                _unstamp(d)
    _settle(scene, extras2, bef2, {}, tidy=False)
    _unstamp(ai)
    _set_collections(scene, ai, item["collections"])
    new_id = "a-" + uuid.uuid4().hex[:10]
    _stamp(ai, new_id)
    ai.name = item["ai_name"]
    if delta:
        c, xs, touched = _scan(scene, "a-", force={old, new_id}, sweep=False)
        touched |= {old, new_id}
    else:
        ensure_ids(scene, prefix="a-")
    del entry["items"][old]
    if not entry["items"]:
        _undo_drop(_state().undo.pop(pid))
    if delta:
        return {"status": "ok", "delta": True, "pre": pre, "new": new_id, "gen": [c["epoch"], c["n"]],
                "sel": sorted(c["sel"]), "before": {k: cur[k] for k in touched if k in cur},
                "after": {k: _emit(c, k, None, xs) for k in touched if k in c["recs"]},
                "deleted": sorted(k for k in touched if k in cur and k not in c["recs"])}
    return {"status": "ok", "before": cur, "after": records(scene, values="all"), "new": new_id}

def cleanup_scenes(args):
    """删掉之前实验留下的场景，以及只属于这些场景的对象和它们用过的数据。只动名字以 prefix 开头的场景。"""
    prefix = args["prefix"]
    doomed = [sc for sc in bpy.data.scenes if sc.name.startswith(prefix)]
    keep = [sc for sc in bpy.data.scenes if not sc.name.startswith(prefix)]
    if not doomed:
        return {"scenes": [], "objects": 0}
    if not keep:
        keep = [bpy.data.scenes.new("Scene")]
    for w in bpy.context.window_manager.windows:
        if w.scene in doomed:
            w.scene = keep[0]
    objs, datas, mats, colls = set(), set(), set(), set()
    for sc in doomed:
        for o in sc.objects:
            objs.add(o)
        for c in sc.collection.children_recursive:
            colls.add(c)
    names = [sc.name for sc in doomed]
    for sc in doomed:
        bpy.data.scenes.remove(sc)
    removed = 0
    for o in objs:
        if not o.users_scene:
            if o.data is not None:
                datas.add(o.data)
            for sl in o.material_slots:
                if sl.material is not None:
                    mats.add(sl.material)
            bpy.data.objects.remove(o, do_unlink=True)
            removed += 1
    for pool, items in ((bpy.data.meshes, datas), (bpy.data.materials, mats), (bpy.data.collections, colls)):
        for x in list(items):
            try:
                if x.users == 0:
                    pool.remove(x)
            except Exception:
                pass
    for x in list(datas):
        for pool in (bpy.data.lights, bpy.data.curves, bpy.data.cameras):
            try:
                if x.users == 0 and x.name in pool and pool[x.name] == x:
                    pool.remove(x)
            except Exception:
                pass
    return {"scenes": names, "objects": removed}


# ---------------------------------------------------------------------------
# 方式二：各自一个窗口，实时同步。人和 AI 各开一个 Blender，运行时通过两边的 MCP 插件在它们之间搬对象。
# ---------------------------------------------------------------------------
def export_objects(args):
    """把指定编号的对象（连同网格、材质等依赖）写进一个临时 .blend。
    inline=True 时读成 base64 放进返回值（两个 Blender 不在同一台机器上时用），否则返回文件路径。"""
    scene = _scene(args)
    ensure_ids(scene, prefix=args.get("prefix", "h-"))
    ids = set(args["ids"])
    objs = [o for o in _tracked(scene) if o.get(ID_KEY) in ids]
    recs = records(scene, only=ids)
    path = os.path.join(tempfile.gettempdir(), f"rightofway_x_{uuid.uuid4().hex[:10]}.blend")
    inline = bool(args.get("inline"))
    bpy.data.libraries.write(path, set(objs), fake_user=False, compress=inline)
    out = {"records": recs, "names": {o.get(ID_KEY): o.name for o in objs}}
    if inline:
        with open(path, "rb") as f:
            out["data"] = base64.b64encode(f.read()).decode("ascii")
        os.remove(path)
    else:
        out["path"] = path
    return out


def apply_sync(args):
    """把另一边导出的对象按计划放进当前场景。

    args:
      path / data   export_objects 的结果（文件路径，或 base64）
      items         [{"id", "op": create|whole|faces|delete, "name": 源文件里的名字,
                      "faces": [...], "record": 源记录, "guard": {面: 指纹}}]
                    guard 是规划时看到的这一边的指纹：执行时如果已经变了（人刚好又改了），这一项跳过。
      known         {编号: {面: 指纹}}，返回的记录只带和它不同的面的值
      undo_push     推一个撤销步（人那一边）
    """
    scene = _scene(args)
    ensure_ids(scene, prefix=args.get("prefix", "h-"))
    path, tmp = args.get("path"), None
    if args.get("data"):
        tmp = path = os.path.join(tempfile.gettempdir(), f"rightofway_in_{uuid.uuid4().hex[:10]}.blend")
        with open(tmp, "wb") as f:
            f.write(base64.b64decode(args["data"]))
    cur = records(scene)
    applied, skipped, face_errors, report = [], [], [], {}
    todo = []
    for it in args.get("items", []):
        cid, rec = it["id"], cur.get(it["id"])
        if it["op"] == "create":
            if rec is not None:
                skipped.append({"id": cid, "reason": "exists"})
                continue
        else:
            if rec is None:
                skipped.append({"id": cid, "reason": "missing"})
                continue
            if rec["editing"]:
                skipped.append({"id": cid, "reason": "editing"})
                continue
            guard = it.get("guard") or {}
            if any(rec["aspects"].get(f) != fp for f, fp in guard.items()):
                skipped.append({"id": cid, "reason": "changed"})
                continue
        todo.append(it)
    for it in todo:
        if it["op"] == "delete":
            o = _find(scene, it["id"])
            if o is not None:
                bpy.data.objects.remove(o, do_unlink=True)
            applied.append(it["id"])
    need = [it for it in todo if it["op"] in ("create", "whole", "faces")]
    if need:
        loaded, extras, bef = _append(path, [it["name"] for it in need])
        temps = []
        # 先放整个换入的（新建的对象可能是别的对象的父对象），再按面复制
        for it in sorted(need, key=lambda x: x["op"] == "faces"):
            src = loaded.get(it["name"])
            if src is None:
                skipped.append({"id": it["id"], "reason": "not_in_source"})
                continue
            rec = it["record"]
            if it["op"] in ("create", "whole"):
                _put_in_place(scene, src, it["id"], rec["name"], rec.get("collections", []))
                applied.append(it["id"])
                continue
            temps.append(src)
            dst = _find(scene, it["id"])
            base_copy = dst.copy()
            temps.append(base_copy)
            want = {f: (base_copy, cur[it["id"]], fp) for f, fp in cur[it["id"]]["aspects"].items()}
            for f in it["faces"]:
                if f in rec["aspects"]:
                    want[f] = (src, rec, rec["aspects"][f])
            left = apply_faces(scene, dst, want)
            if left:
                face_errors.append({"id": it["id"], "faces": left})
            applied.append(it["id"])
        for t in temps:
            try:
                bpy.data.objects.remove(t, do_unlink=True)
            except Exception:
                pass
        _settle(scene, extras, bef, report, tidy=False)
    if tmp:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if args.get("path") and args.get("remove_source"):
        try:
            os.remove(args["path"])
        except OSError:
            pass
    undo_pushed = _try_undo_push(args.get("undo_message", "RightOfWay: 同步")) if args.get("undo_push") and applied else False
    known = args.get("known")
    return {"applied": applied, "skipped": skipped, "face_errors": face_errors,
            "dangling": report.get("dangling", []), "undo_pushed": undo_pushed,
            "records": records(scene, values=known if known is not None else "all"), "labels": face_labels()}


# ---------------------------------------------------------------------------
# 方式二：各自一份，存盘后合并
# ---------------------------------------------------------------------------
def _open(path):
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)


def new_file(args):
    """新建一个没有任何对象的 .blend 文件。"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=args["path"], check_existing=False)
    return {"path": args["path"]}


STAMP_KEY = "rightofway_base"          # 方式二文件兜底：这份内容是从第几版合并结果打开的（跟着内容走）


def dump_file(args):
    _open(args["path"])
    scene = _scene(args)
    ensure_ids(scene, prefix=args.get("prefix", "h-"), deterministic=True)
    stamp = scene.get(STAMP_KEY)
    return {"records": records(scene), "labels": face_labels(),
            "stamp": stamp if isinstance(stamp, str) else None}


def edit_file(args):
    """打开文件、执行脚本、保存到 save_to。用来模拟 AI 用 computer use 改自己那一份：
    脚本不会给新对象盖章，和真实的界面操作一样。"""
    _open(args["path"])
    error = None
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            exec(args["code"], {"bpy": bpy, "__name__": "__rightofway_agent__"})
    except Exception:
        error = traceback.format_exc(limit=3)
    bpy.ops.wm.save_as_mainfile(filepath=args.get("save_to", args["path"]), check_existing=False)
    return {"error": error, "stdout": out.getvalue()[-4000:]}


def merge_file(args):
    """打开 base（人那一份），按计划换入、删除对象，保存到 out。

    args:
      base      作为起点的文件（人那一份的拷贝）
      out       输出路径
      delete    [编号]
      take      [{"id", "source", "name", "collections", "candidate": bool, "aspects": [...], "record": {...}}]
                source 是对象所在的文件（AI 那一份，或者上一版合并结果）；
                有 aspects 时只把这几个面复制到人那一份的同一个对象上，否则整个换入
      prefix    base 里没盖章的新对象用的前缀（人那一份用 h-）
    """
    _open(args["base"])
    scene = _scene(args)
    ensure_ids(scene, prefix=args.get("prefix", "h-"), deterministic=True)
    report = {}
    removed = []
    for cid in args.get("delete", []):
        o = _find(scene, cid)
        if o is not None:
            bpy.data.objects.remove(o, do_unlink=True)
            removed.append(cid)
    takes = args.get("take", [])
    # 1. 整个换入（以及候选）
    by_source = {}
    for t in takes:
        if not t.get("aspects"):
            by_source.setdefault(t["source"], []).append(t)
    for source, items in by_source.items():
        loaded, extras, bef = _append(source, [t["name"] for t in items])
        for t in items:
            obj = loaded.get(t["name"])
            if obj is None:
                report.setdefault("missing", []).append(t["id"])
            elif t.get("candidate"):
                _put_candidate(scene, obj, t["id"], t["name"])
            else:
                _put_in_place(scene, obj, t["id"], t["name"], t.get("collections", []))
        _settle(scene, extras, bef, report)

    # 2. 按面合并：同一个对象的几个面可能分别来自 AI 那一份、上一版合并结果，其余面保持人那一份
    by_obj = {}
    for t in takes:
        if t.get("aspects"):
            by_obj.setdefault(t["id"], []).append(t)
    if by_obj:
        cache = {}
        base_recs = records(scene)
        appended = []                                  # (extras, before)
        temps = []
        sources = {}
        for source in sorted({t["source"] for ts in by_obj.values() for t in ts}):
            names = [t["name"] for ts in by_obj.values() for t in ts if t["source"] == source]
            loaded, extras, bef = _append(source, names)
            sources[source] = loaded
            appended.append((extras, bef))
            temps += list(loaded.values())
        for cid, ts in by_obj.items():
            cur = _find(scene, cid)
            if cur is None or cid not in base_recs:
                report.setdefault("missing", []).append(cid)
                continue
            base_copy = cur.copy()                     # 人那一份的原样：不换的面从这里取
            temps.append(base_copy)
            want = {f: (base_copy, base_recs[cid], fp) for f, fp in base_recs[cid]["aspects"].items()}
            for t in ts:
                src = sources[t["source"]].get(t["name"])
                if src is None:
                    report.setdefault("missing", []).append(cid)
                    continue
                for face in t["aspects"]:
                    want[face] = (src, t["record"], t["record"]["aspects"][face])
            left = apply_faces(scene, cur, want)
            if left:
                report.setdefault("face_errors", []).append({"id": cid, "faces": left})
        for tmp in temps:
            bpy.data.objects.remove(tmp, do_unlink=True)
        for extras, bef in appended:
            _settle(scene, extras, bef, report)
    result = records(scene)
    if args.get("stamp") is not None:
        scene[STAMP_KEY] = str(args["stamp"])
    bpy.ops.wm.save_as_mainfile(filepath=args["out"], check_existing=False)
    return {"records": result, "removed": removed, "dangling": report.get("dangling", []),
            "missing": report.get("missing", []), "face_errors": report.get("face_errors", []),
            "labels": face_labels()}


def _rightofway_out(result):
    # 只输出 ASCII（中文转成 \uXXXX），避免 Windows 上 Blender 的标准输出编码问题
    print(MARK_BEGIN + json.dumps(result, ensure_ascii=True, default=str) + MARK_END)
