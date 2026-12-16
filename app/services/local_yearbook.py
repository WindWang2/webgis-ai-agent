"""中国县域统计年鉴（乡镇卷）+ 县域面板数据入库与查询服务。

数据流：
- ``python manage.py yearbook-ingest`` 扫描
  ``<LOCAL_GEODATA_DIR>/EXCEL-中国县域统计年鉴（乡镇卷）/``：
  - 历年 zip 内「乡镇基本情况」xlsx（2014-2025，双行表头、目录名逐年漂移）
    → 动态定位表头行、跨年列名归一 → 乡镇行（名称 = 区县名 + 乡镇名）；
  - 区县连接：与 district.shp 的 dt_name 做最长前缀匹配（含 县↔区 改名
    别名、多省重名用文件名省份消歧），写入 district_adcode；
  - 县域面板 xlsx（2000-2024，自带 区县代码）→ county_panel。
- 产物 ``<LOCAL_GEODATA_DIR>/yearbook/yearbook.sqlite``：
  - township_yearbook(pub_year, full_name, district_adcode, indicators JSON)
  - county_panel(year, adcode, county, indicators JSON)
  - township_centers(name, adcode, lng, lat)（gd-poi-ingest 回填乡镇中心点）
  - meta（连接率/指标词表/生成时间）。

查询面：catalog / query_township / query_county_panel，供工具与路由共用。
坐标系：本库纯属性表；空间连接由调用方用 adcode 去 district.shp 取几何，
或用 township_centers 的 WGS84 点。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

from app.core.config import settings

logger = logging.getLogger(__name__)

# ── 路径与数据可用性 ──────────────────────────────────────────────────────


def yearbook_root() -> Path:
    root = (settings.LOCAL_GEODATA_DIR or "").strip()
    return Path(root).expanduser() if root else Path("data")


def yearbook_db_path() -> Path:
    return yearbook_root() / "yearbook" / "yearbook.sqlite"


def yearbook_source_dir() -> Path:
    return yearbook_root() / "EXCEL-中国县域统计年鉴（乡镇卷）"


def yearbook_available() -> bool:
    return yearbook_db_path().exists()


# ── 跨年表头归一（2014-2025 实测表头 → 规范指标名）────────────────────────

_WS = re.compile(r"\s+")
_PAREN = re.compile(r"[（(][^）)]*[）)]")

# 规范指标名 → 值单位说明（入库 key 即规范名，查询侧无需再解释单位）。
INDICATOR_UNITS = {
    "行政区域面积(公顷)": "公顷",
    "居民委员会（社区）个数(个)": "个",
    "村民委员会个数(个)": "个",
    "常住人口(人)": "人",
    "户籍人口(人)": "人",
    "城镇建成区人口(人)": "人",
    "从业人员(人)": "人",
    "二三产业从业人员(人)": "人",
    "企业个数(个)": "个",
    "企业从业人员(人)": "人",
    "工业企业个数(个)": "个",
    "规模以上工业企业个数(个)": "个",
    "工业总产值(万元)": "万元",
    "城镇建成区面积(公顷)": "公顷",
    "营业面积50平方米以上商店或超市个数(个)": "个",
}


def _clean_header(v: Any) -> str:
    return _WS.sub("", str(v or ""))


def normalize_indicator(merged: str) -> Optional[str]:
    """把（双行合并后的）表头归一为规范指标名；未识别返回 None（保留原名入库）。"""
    t = _PAREN.sub("", _clean_header(merged))
    # 顺序即优先级：长词在前，防止「工业企业个数」被「企业个数」截胡。
    rules: List[Tuple[Tuple[str, ...], str]] = [
        (("规模以上",), "规模以上工业企业个数(个)"),
        (("营业面积50平方米以上",), "营业面积50平方米以上商店或超市个数(个)"),
        (("居民委员会", "居委会"), "居民委员会（社区）个数(个)"),
        (("村民委员会", "村委会"), "村民委员会个数(个)"),
        (("二三产业从业人员",), "二三产业从业人员(人)"),
        (("工业企业单位", "工业企业个数", "工业企业数"), "工业企业个数(个)"),
        (("企业从业人员",), "企业从业人员(人)"),
        (("企业个数",), "企业个数(个)"),
        (("城镇建成区面积",), "城镇建成区面积(公顷)"),
        (("城镇建成区总人口", "城镇建成区常住人口"), "城镇建成区人口(人)"),
        (("工业总产值",), "工业总产值(万元)"),
        (("行政区域面积",), "行政区域面积(公顷)"),
        (("常住人口",), "常住人口(人)"),
        (("户籍人口",), "户籍人口(人)"),
        (("从业人员",), "从业人员(人)"),
    ]
    for keys, canonical in rules:
        if any(k in t for k in keys):
            return canonical
    return None


def _jsonable(v: Any) -> Any:
    """numpy 标量 → JSON 可序列化的 Python 标量；NaN/None → None。

    真实年鉴 xlsx 的数值常为文本型（'7455'），此处顺手数字化，
    让查询侧能直接做数值比较/排序。
    """
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        try:
            v = v.item()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if s and (s.lstrip("-").replace(".", "", 1).isdigit()):
            f = float(s)
            return int(f) if f.is_integer() else f
    return v


# ── 行政区连接（district.shp 最长前缀匹配 + 改名别名）────────────────────


class DistrictIndex:
    """district.shp 名称索引：最长前缀匹配、县↔区 改名别名、多省消歧。"""

    def __init__(self, gdf: pd.DataFrame) -> None:
        df = pd.DataFrame({
            "dt_name": gdf["dt_name"].astype(str),
            "dt_adcode": gdf["dt_adcode"].astype(str).str.zfill(6),
            "pr_name": gdf["pr_name"].astype(str),
            "ct_name": gdf.get("ct_name", pd.Series([""] * len(gdf))).astype(str),
        })
        self._by_name: Dict[str, List[Dict[str, str]]] = {}
        for rec in df.to_dict("records"):
            self._by_name.setdefault(rec["dt_name"], []).append(rec)
            # 县↔区 改名别名（2014-2025 大量撤县设区；仅当别名不与真实区县名冲突时注册）
            alias = self._suffix_alias(rec["dt_name"])
            if alias and alias not in self._by_name:
                self._by_name.setdefault(alias, []).append({**rec, "alias_of": rec["dt_name"]})
        self.max_name_len = max((len(k) for k in self._by_name), default=0)

    @staticmethod
    def _suffix_alias(name: str) -> Optional[str]:
        if name.endswith("县") and not name.endswith("自治县"):
            return name[:-1] + "区"
        if name.endswith("区") and len(name) > 2:
            return name[:-1] + "县"
        return None

    def match(self, full_name: str, province_hint: str = "") -> Optional[Dict[str, str]]:
        """最长前缀匹配 full_name 的区县部分；province_hint 消歧同名区县。

        返回记录含 dt_name（SHP 真名）/alias_of（经别名匹配时的真名），
        前缀长度按真名长度截取（县↔区 别名等长，安全）。
        """
        for size in range(min(self.max_name_len, len(full_name) - 1), 1, -1):
            hits = self._by_name.get(full_name[:size])
            if not hits:
                continue
            chosen = hits[0]
            for h in hits:
                if h["pr_name"] == province_hint:
                    chosen = h
                    break
            return chosen
        return None


def _load_district_index() -> Optional[DistrictIndex]:
    try:
        from app.tools.local_admin import _load_level

        gdf = _load_level("district")
        if gdf is None or "dt_name" not in gdf.columns:
            return None
        return DistrictIndex(gdf)
    except Exception as exc:  # noqa: BLE001 - 连接失败时行照收，adcode 置空
        logger.error("[yearbook] district index unavailable: %s", exc)
        return None


# ── 乡镇卷解析 ────────────────────────────────────────────────────────────

_STOP_ROW = re.compile(r"^(续表|单位[:：]|计算单位|注[:：]|备注|数据来源)")
_SHEET_OK = re.compile(r"乡镇基本情况")


def _find_header_row(raw: pd.DataFrame) -> Optional[int]:
    for i in range(min(10, len(raw))):
        if _clean_header(raw.iat[i, 0]).startswith("名称"):
            return i
    return None


def _merged_headers(raw: pd.DataFrame, hdr: int) -> List[str]:
    """双行表头合并：下一行 #子表头（如 #规模以上）前置拼进上一行。"""
    r1 = [_clean_header(v) for v in raw.iloc[hdr]]
    r2 = (
        [_clean_header(v) for v in raw.iloc[hdr + 1]]
        if hdr + 1 < len(raw) else [""] * len(r1)
    )
    cols: List[str] = []
    for a, b in zip(r1[1:], r2[1:]):  # 首列「名称」跳过
        if b.startswith("#"):  # 子表头（如 #规模以上）：置前拼进主表头（主表头可为空）
            cols.append(b[1:] + a)
        elif a not in ("", "nan"):
            cols.append(a + b)
        else:
            # 主表头为空/nan 不能把该列踢出 cols：数据行同位仍有值，删列会让
            # 其后所有列整体前移。保留占位维持对齐；子表头非 "#" 时直接作列名。
            cols.append(b if b not in ("", "nan") else "")
    return cols


def _sheet_rows(
    raw: pd.DataFrame,
    pub_year: int,
    province_hint: str,
    idx: Optional[DistrictIndex],
) -> List[Tuple[Any, ...]]:
    hdr = _find_header_row(raw)
    if hdr is None:
        return []
    cols = _merged_headers(raw, hdr)
    rows: List[Tuple[Any, ...]] = []
    for rec in raw.iloc[hdr + 1:].itertuples(index=False):
        full = _clean_header(rec[0])
        if (
            len(full) < 2
            or full in ("nan", "名称")
            or _STOP_ROW.match(full)
            or full == province_hint
        ):
            continue
        values = [_jsonable(v) for v in rec[1 : 1 + len(cols)]]
        if not any(v is not None and str(v) != "" for v in values):
            continue  # 整行无数据（表尾空白/省名行/章节行）
        indicators: Dict[str, object] = {}
        for merged, v in zip(cols, values):
            if v is None or str(v) == "" or not merged:
                continue  # 空占位列只保对齐，不产生无名指标
            key = normalize_indicator(merged) or merged
            indicators[key] = v
        if not indicators:
            continue
        hit = idx.match(full, province_hint) if idx else None
        if hit:
            prefix_len = len(hit.get("alias_of") or hit["dt_name"])
            district = full[:prefix_len]
            township = full[prefix_len:] or district
            rows.append((
                pub_year, full, township, hit["dt_adcode"],
                hit["pr_name"], hit["ct_name"], district,
                json.dumps(indicators, ensure_ascii=False),
            ))
        else:
            rows.append((
                pub_year, full, full, None, None, None, None,
                json.dumps(indicators, ensure_ascii=False),
            ))
    return rows


_YEARBOOK_ZIP_RE = re.compile(r"^(20\d{2})-EXCEL")


def _province_hint(filename: str) -> str:
    """文件名省份提示：「…】四川省、贵州省.xlsx」→ 四川省（续表归属首省）。"""
    m = re.search(r"】([^】/]+?)\.xlsx$", filename)
    return m.group(1).split("、")[0].strip() if m else ""


def iter_yearbook_zips(source: Optional[Path] = None) -> List[Tuple[int, Path]]:
    out: List[Tuple[int, Path]] = []
    for p in sorted((source or yearbook_source_dir()).glob("*.zip")):
        m = _YEARBOOK_ZIP_RE.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    return out


_SCHEMA = """
CREATE TABLE IF NOT EXISTS township_yearbook (
  pub_year        INTEGER NOT NULL,
  full_name       TEXT NOT NULL,
  township        TEXT,
  district_adcode TEXT,
  province        TEXT,
  city            TEXT,
  district        TEXT,
  indicators      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_township_year ON township_yearbook(pub_year);
CREATE INDEX IF NOT EXISTS idx_township_name ON township_yearbook(full_name);
CREATE INDEX IF NOT EXISTS idx_township_adcode ON township_yearbook(district_adcode);
CREATE TABLE IF NOT EXISTS county_panel (
  year       INTEGER NOT NULL,
  adcode     TEXT NOT NULL,
  province   TEXT,
  city       TEXT,
  county     TEXT,
  region     TEXT,
  indicators TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_panel_adcode_year ON county_panel(adcode, year);
CREATE INDEX IF NOT EXISTS idx_panel_county ON county_panel(county);
CREATE TABLE IF NOT EXISTS township_centers (
  name     TEXT NOT NULL,
  adcode   TEXT,
  lng      REAL,
  lat      REAL,
  province TEXT,
  city     TEXT,
  county   TEXT,
  PRIMARY KEY (adcode, name)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def _open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    return conn


#: 单年导入完成标记的 meta key 前缀（值恒 '1'）。完成标记与年内数据同一
#: 事务落盘 —— 行存在 ≠ 完成，崩溃即整体回滚。
_YEAR_COMPLETE_PREFIX = "yearbook_year_complete:"


def _completed_years(conn: sqlite3.Connection) -> set:
    """meta 表标记「整年导入完成」的出版年集合。

    旧版按 ``SELECT DISTINCT pub_year`` 推导 done，而年内 DELETE 与逐
    sheet INSERT 各自提交 —— 中途崩溃留下半个年份的行，重跑却因「行已
    存在」静默跳过，半年度被当作完整数据服务。完成标记随年内事务提交，
    是唯一可信的完成度事实源。
    """
    out: set = set()
    for (key,) in conn.execute(
        "SELECT key FROM meta WHERE key LIKE ?", (_YEAR_COMPLETE_PREFIX + "%",)
    ):
        tail = str(key)[len(_YEAR_COMPLETE_PREFIX):]
        if tail.isdigit():
            out.add(int(tail))
    return out


def _mark_year_complete(conn: sqlite3.Connection, pub_year: int) -> None:
    """标记某出版年整年导入完成（与年内数据同一事务内调用）。"""
    conn.execute(
        "INSERT OR REPLACE INTO meta VALUES (?, '1')",
        (f"{_YEAR_COMPLETE_PREFIX}{pub_year}",),
    )


def _excel_sheets(data_or_path: bytes | Path | str | BytesIO) -> pd.ExcelFile:
    target = BytesIO(data_or_path) if isinstance(data_or_path, bytes) else data_or_path
    try:
        return pd.ExcelFile(target, engine="calamine")
    except Exception:  # noqa: BLE001 - calamine 不可用时退 openpyxl
        return pd.ExcelFile(target, engine="openpyxl")


def ingest_yearbook(
    source: Optional[Path] = None,
    *,
    force: bool = False,
    years: Optional[Iterable[int]] = None,
    progress_cb: Optional[Any] = None,
) -> Dict[str, object]:
    """乡镇卷 zip 系列 → township_yearbook。幂等：默认跳过已标记完成的年份。

    中断恢复语义：年内 DELETE + 全部 sheet INSERT + 完成标记收进**单个
    事务** —— 中途崩溃整体回滚，重跑见「无行无标记」→ 整年重导。旧版
    遗留的残缺年（有行无完成标记）同样整年重导，并在 stats 的
    ``reimported_incomplete`` 披露，绝不把半年度当完整数据服务。
    """
    db = yearbook_db_path()
    conn = _open_db(db)
    stats: Dict[str, object] = {"zips": 0, "years": [], "skipped": 0}
    try:
        completed = _completed_years(conn)
        partial_years = {
            r[0] for r in conn.execute("SELECT DISTINCT pub_year FROM township_yearbook")
        } - completed
        idx = _load_district_index()
        if idx is None:
            logger.warning("[yearbook] district.shp 不可用：乡镇行将缺少 adcode 连接")
        want = set(years) if years else None
        for pub_year, zpath in iter_yearbook_zips(source):
            if want and pub_year not in want:
                continue
            if pub_year in completed and not force:
                stats["skipped"] += 1
                continue
            if pub_year in partial_years:
                stats.setdefault("reimported_incomplete", []).append(pub_year)
            year_rows = 0
            # 年内原子边界：DELETE + 逐 sheet INSERT + 完成标记同一事务。
            with conn:
                conn.execute(
                    "DELETE FROM township_yearbook WHERE pub_year=?", (pub_year,)
                )
                with zipfile.ZipFile(zpath) as zf:
                    for name in zf.namelist():
                        if not name.endswith(".xlsx") or not _SHEET_OK.search(name):
                            continue
                        hint = _province_hint(name.rsplit("/", 1)[-1])
                        excel = _excel_sheets(zf.read(name))
                        for sheet in excel.sheet_names:
                            if sheet.upper().startswith("CNKI"):
                                continue
                            rows = _sheet_rows(
                                excel.parse(sheet, header=None), pub_year, hint, idx,
                            )
                            if rows:
                                year_rows += len(rows)
                                conn.executemany(
                                    "INSERT INTO township_yearbook VALUES (?,?,?,?,?,?,?,?)",
                                    rows,
                                )
                _mark_year_complete(conn, pub_year)
            stats["zips"] += 1
            stats["years"].append(pub_year)
            stats[f"rows_{pub_year}"] = year_rows
            logger.info("[yearbook] %s 出版年: %s 乡镇行", pub_year, year_rows)
            if progress_cb:
                try:
                    progress_cb(pub_year, year_rows)
                except Exception:  # noqa: BLE001
                    pass
        total = conn.execute("SELECT COUNT(*) FROM township_yearbook").fetchone()[0]
        linked = conn.execute(
            "SELECT COUNT(*) FROM township_yearbook WHERE district_adcode IS NOT NULL"
        ).fetchone()[0]
        stats["rows"] = total
        stats["linked"] = linked
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta VALUES ('township_link_rate', ?)",
                (f"{linked}/{total}",),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta VALUES ('generated_at', datetime('now'))"
            )
        return stats
    finally:
        conn.close()


# ── 面板数据（county_panel）──────────────────────────────────────────────

_PANEL_META_COLS = {"年份", "省份", "城市", "区县", "区县代码", "所属地域"}


def ingest_county_panel(
    xlsx_path: Optional[Path] = None,
    *,
    force: bool = False,
) -> Dict[str, object]:
    path = (
        Path(xlsx_path) if xlsx_path
        else yearbook_source_dir() / "【数据年份2000-2024】中国县域面板数据.xlsx"
    )
    if not path.exists():
        return {"error": f"未找到面板数据: {path}"}
    conn = _open_db(yearbook_db_path())
    try:
        if (
            not force
            and conn.execute("SELECT COUNT(*) FROM county_panel").fetchone()[0] > 0
        ):
            return {"skipped": True}
        xl = _excel_sheets(path)
        sheet = "原始数据" if "原始数据" in xl.sheet_names else xl.sheet_names[0]
        df = xl.parse(sheet)
        rows = []
        for rec in df.to_dict("records"):
            indicators = {
                k: _jsonable(v)
                for k, v in rec.items()
                if k not in _PANEL_META_COLS and _jsonable(v) is not None
            }
            adcode = _jsonable(rec.get("区县代码"))
            if adcode is None:
                continue
            year_value = _jsonable(rec.get("年份"))
            if year_value is None:
                continue
            try:
                year = int(year_value)
            except (ValueError, TypeError, OverflowError):
                continue
            rows.append((
                year,
                str(adcode).zfill(6),
                rec.get("省份"), rec.get("城市"), rec.get("区县"), rec.get("所属地域"),
                json.dumps(indicators, ensure_ascii=False),
            ))
        with conn:
            conn.execute("DELETE FROM county_panel")
            conn.executemany("INSERT INTO county_panel VALUES (?,?,?,?,?,?,?)", rows)
        vocab = sorted({k for r in rows for k in json.loads(r[6])})
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta VALUES ('panel_indicators', ?)",
                (json.dumps(vocab, ensure_ascii=False),),
            )
        return {"rows": len(rows), "indicators": len(vocab)}
    finally:
        conn.close()


# ── 查询面（工具 / 路由共用）─────────────────────────────────────────────


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> List[Dict[str, object]]:
    cur = conn.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _ro_conn() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{yearbook_db_path()}?mode=ro", uri=True)


def yearbook_catalog() -> Dict[str, object]:
    if not yearbook_available():
        return {
            "available": False,
            "error": "年鉴库未生成",
            "correction_hint": "运行 python manage.py yearbook-ingest 预处理后重试。",
        }
    conn = _ro_conn()
    try:
        out: Dict[str, object] = {"available": True, "db": str(yearbook_db_path())}
        try:
            out["township_years"] = [
                r[0] for r in conn.execute(
                    "SELECT DISTINCT pub_year FROM township_yearbook ORDER BY 1"
                )
            ]
            total = conn.execute("SELECT COUNT(*) FROM township_yearbook").fetchone()[0]
            linked = conn.execute(
                "SELECT COUNT(*) FROM township_yearbook WHERE district_adcode IS NOT NULL"
            ).fetchone()[0]
            out["township_rows"] = total
            out["township_link_rate"] = f"{linked}/{total}"
        except sqlite3.OperationalError:
            out["township_years"] = []
        try:
            out["panel_years"] = [
                r[0] for r in conn.execute(
                    "SELECT DISTINCT year FROM county_panel ORDER BY 1"
                )
            ]
            out["panel_rows"] = conn.execute("SELECT COUNT(*) FROM county_panel").fetchone()[0]
        except sqlite3.OperationalError:
            out["panel_years"] = []
        vocab = conn.execute(
            "SELECT value FROM meta WHERE key='panel_indicators'"
        ).fetchone()
        out["panel_indicators"] = json.loads(vocab[0]) if vocab else []
        try:
            out["township_centers"] = conn.execute(
                "SELECT COUNT(*) FROM township_centers"
            ).fetchone()[0]
        except sqlite3.OperationalError:
            out["township_centers"] = 0
        out["note"] = (
            "query_local_yearbook(dataset='township'|'county_panel')；"
            "pub_year 为出版年份（数据年一般为其前一年）。"
        )
        return out
    finally:
        conn.close()


def _literal_like(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _indicator_filter(
    full: Dict[str, object], indicators: Optional[List[str]]
) -> Dict[str, object]:
    """Filter indicator dict by exact key or case-insensitive substring."""
    if not indicators:
        return full
    lowered = [ind.strip().lower() for ind in indicators if ind and ind.strip()]
    if not lowered:
        return full
    return {
        k: v
        for k, v in full.items()
        if k in indicators or any(ind in k.lower() for ind in lowered)
    }


# ── 指标目录的主体覆盖判定 ────────────────────────────────────────────────
# 指标名里的供需语义（县域面板词汇）：需求侧 = 需要服务的人，供给侧 = 提供
# 服务的设施/人员。只用于给匹配结果排序与派生比率的分子/分母识别，不改指标。
_DEMAND_MARKERS = ("在校生", "学生", "人口", "户数", "从业人员")
_SUPPLY_MARKERS = ("学校数", "教师数", "医院", "卫生院", "床位", "机构数", "站点")
#: free-text 主体里的填充词：去掉后按 CJK 二元组匹配（"各区县小学资源供需" → 小学）
_SUBJECT_FILLERS = re.compile(
    r"各区县|各乡镇|各街道|各区|各县|各市|各|的|与|和|及|、|，|,|\s+|"
    r"资源|情况|数据|分布|统计|数量|供需|规模|现状|评价|评估|分析|是否|不均"
)
_CJK = re.compile(r"[\u4e00-\u9fff]{2}")
#: 指标名尾部的计量单位：「普通小学学校数(个)」「医院数（个）」—— 全角 / 半角
#: 括号都认。设施数 = 计量单位是机构 / 场所的计数单位；人员数（人）、床位数
#: 一类不是。只看单位后缀，不依赖某个数据集的列名写法。
_UNIT_SUFFIX_RE = re.compile(r"[（(]([^（）()]+)[)）]\s*$")
_FACILITY_COUNT_UNITS = frozenset({"个", "所", "家", "处", "座"})


def indicator_unit(name: str) -> str:
    """指标名尾部的计量单位；没有括注单位 → 空串。"""
    match = _UNIT_SUFFIX_RE.search(str(name or "").strip())
    return match.group(1).strip() if match else ""


def is_facility_count(name: str) -> bool:
    """供给侧里的设施数指标（按计量单位判定）。"""
    return indicator_unit(name) in _FACILITY_COUNT_UNITS


def panel_indicators() -> List[str]:
    """县域面板指标名（年鉴库不可用时为空 —— 调用方据此放弃年鉴路径）。"""
    try:
        catalog = yearbook_catalog()
    except Exception as e:  # noqa: BLE001 — 目录读取失败按「未覆盖」披露，不阻断调用方
        logger.warning("[local_yearbook] panel indicators unavailable: %s", e)
        return []
    indicators = catalog.get("panel_indicators")
    if not isinstance(indicators, list):
        return []
    return [name for name in indicators if isinstance(name, str) and name]


def latest_panel_year() -> Optional[int]:
    """县域面板最新数据年（目录不可用返回 None，由调用方决定缺省）。"""
    try:
        years = yearbook_catalog().get("panel_years") or []
    except Exception:  # noqa: BLE001 — 同 panel_indicators：披露式降级
        return None
    numeric = [int(y) for y in years if isinstance(y, (int, float)) and not isinstance(y, bool)]
    return max(numeric) if numeric else None


def latest_complete_panel_year(
    region: str, level: str, indicators: Sequence[str], *, lookback: int = 6,
) -> Optional[int]:
    """范围内这些指标「最近一个数据基本完整的年份」。

    最新年份常未收齐（实测县域面板 2024 年成都仅 13/20 个区县有小学指标），
    按它出图会有一片 No data。取最近若干年里、有值的行政区数达到峰值九成
    的最新一年；没有数据 / 查询失败返回 None（调用方决定缺省）。
    """
    if not region or not indicators:
        return None
    try:
        years = sorted(
            int(y) for y in (yearbook_catalog().get("panel_years") or [])
            if isinstance(y, (int, float)) and not isinstance(y, bool)
        )[-max(1, int(lookback)):]
        if not years:
            return None
        rows = query_county_panel(
            province=region if level == "province" else "",
            city=region if level == "city" else "",
            year_from=years[0], year_to=years[-1],
            indicators=list(indicators), limit=2000,
        )
    except Exception as e:  # noqa: BLE001 — 目录/面板不可用按「无数据」披露
        logger.warning("[local_yearbook] complete-year probe failed: %s", e)
        return None
    if not isinstance(rows, dict) or rows.get("error"):
        return None
    per_year: Dict[int, set] = {}
    for row in rows.get("rows") or []:
        if _pick_indicator_value(row.get("indicators") or {}, indicators[0]) is None:
            continue
        key = str(row.get("adcode") or row.get("county") or "")
        per_year.setdefault(int(row.get("year") or 0), set()).add(key)
    if not per_year:
        return None
    peak = max(len(keys) for keys in per_year.values())
    for year in sorted(per_year, reverse=True):
        if len(per_year[year]) >= 0.9 * peak:
            return year
    return None


def disclose_panel_coverage(
    result: Dict[str, object], region: str, level: str, main_indicator: str, year: int,
) -> Dict[str, object]:
    """出图结果的面板覆盖披露：年份未收齐 → 说明并给出数据完整的年份；一个值
    都没有 → 区分「指标名不在目录」（给相近指标）与「该年无值」（给有数据的
    年份）。只加披露键，不改成图数据。"""
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    features = int(metadata.get("features") or 0)
    matched = int(result.get("count") or 0)
    if matched and features and matched < features:
        complete_year = latest_complete_panel_year(region, level, [main_indicator])
        result.setdefault("degraded", []).append(
            f"PANEL_YEAR_INCOMPLETE: {year} 年仅 {matched}/{features} 个行政区有 "
            f"{main_indicator} 的值（其余按无数据渲染）")
        hint = f"{year} 年面板未收齐（{matched}/{features}）"
        if complete_year and complete_year != year:
            hint += f"；{complete_year} 年数据完整，改用 year={complete_year} 重新出图"
        result["correction_hint"] = hint + "。"
        return result
    if not matched:
        if not any(main_indicator.lower() in name.lower() for name in panel_indicators()):
            candidates = match_panel_indicators(main_indicator)
            result["code"] = "UNKNOWN_INDICATOR"
            result["correction_hint"] = (
                f"县域面板没有指标 {main_indicator!r}；indicator 传目录内的完整指标名或其子串"
                + (f"，相近指标：{'、'.join(candidates)}" if candidates else "")
                + "（get_local_stats_catalog 可查全部指标）。")
            return result
        data_year = latest_complete_panel_year(region, level, [main_indicator])
        result["correction_hint"] = (
            f"{year} 年没有 {main_indicator} 的值"
            + (f"；最近有数据的年份是 {data_year}，改用 year={data_year}" if data_year else "")
            + "；并检查 region 与 region_level（city=下辖区县，province=下辖县）。")
    return result


def indicator_supply_role(name: str) -> str:
    """指标名 → "demand" / "supply" / ""（词汇表判定，未知不猜）。"""
    lowered = (name or "").lower()
    if any(marker in lowered for marker in _DEMAND_MARKERS):
        return "demand"
    if any(marker in lowered for marker in _SUPPLY_MARKERS):
        return "supply"
    return ""


def order_supply_demand(names: Sequence[str]) -> List[str]:
    """需求侧在前、供给侧次之，其余保持目录序（稳定排序）。

    供给侧里计量单位为设施计数的设施数优先于 ``(人)`` 的人员数——
    「每所学校的在校生」比「每位教师的在校生」更接近供需缺口的口径。
    """
    def rank(name: str) -> int:
        role = indicator_supply_role(name)
        if role == "demand":
            return 0
        if role == "supply":
            return 1 if is_facility_count(name) else 2
        return 3

    return sorted(names, key=rank)


def _longest_common_run(a: str, b: str) -> int:
    """两个指标名共享的最长连续词干长度（同族判定的证据）。"""
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            run = 0
            while i + run < len(a) and j + run < len(b) and a[i + run] == b[j + run]:
                run += 1
            best = max(best, run)
    return best


def demand_supply_pair(names: Sequence[str]) -> Tuple[str, str]:
    """比率的（分子=需求，分母=供给），按角色识别，不依赖调用方的书写顺序。

    分母优先取计量单位为设施计数的设施数；分子在与分母同族（共享词干最长，
    如「普通小学学校数」对「普通小学在校生数」）的需求指标里取——设施的
    服务人口比总人口更贴合该设施的供需口径。角色不明时退回「首个 / 次个」。
    """
    roles = [indicator_supply_role(name) for name in names]
    supply = next((n for n, r in zip(names, roles) if r == "supply" and is_facility_count(n)), "")
    if not supply:
        supply = next((n for n, r in zip(names, roles) if r == "supply"), "")
    demands = [n for n, r in zip(names, roles) if r == "demand"]
    if supply and demands:
        # max 保持首个出现者胜出（并列时沿用调用方顺序）
        demand = max(
            range(len(demands)),
            key=lambda i: (_longest_common_run(demands[i], supply), -i),
        )
        return demands[demand], supply
    if len(names) >= 2:
        return names[0], names[1]
    return "", ""


def match_panel_indicators(term: str, cap: int = 4) -> List[str]:
    """名称覆盖该主体的面板指标；无命中返回空（= 年鉴不覆盖，调用方走原计划）。

    整词子串命中优先；模型常把整句当主体传进来（"各区县小学资源供需"），
    此时去掉填充词后按 CJK 二元组匹配，按命中二元组数降序、同分保持目录序。
    """
    needle = (term or "").strip().lower()
    if not needle:
        return []
    indicators = panel_indicators()
    matched = [name for name in indicators if needle in name.lower()]
    if not matched:
        folded = _SUBJECT_FILLERS.sub("", needle)
        grams = sorted(set(_CJK.findall(folded)))
        if grams:
            scored = [
                (sum(1 for g in grams if g in name.lower()), index, name)
                for index, name in enumerate(indicators)
            ]
            matched = [name for score, _i, name in sorted(scored, key=lambda t: (-t[0], t[1]))
                       if score]
    return order_supply_demand(matched)[: max(0, int(cap))]


def _append_adcode_clause(
    sql: str, args: List[Any], col: str, code_raw: str
) -> str:
    """Support 6-digit exact district match as well as province/city prefix codes."""
    code = str(code_raw).strip()
    if len(code) == 6 and code.isdigit():
        if code.endswith("0000"):
            args.append(f"{code[:2]}%")
            return sql + f" AND {col} LIKE ?"
        if code.endswith("00"):
            args.append(f"{code[:4]}%")
            return sql + f" AND {col} LIKE ?"
        args.append(code)
        return sql + f" AND {col} = ?"
    args.append(code.zfill(6) if code.isdigit() else code)
    return sql + f" AND {col} = ?"


def query_township(
    name: str = "",
    *,
    pub_year: Optional[int] = None,
    province: str = "",
    city: str = "",
    district_adcode: str = "",
    indicators: Optional[List[str]] = None,
    limit: int = 200,
) -> Dict[str, object]:
    """乡镇卷查询：支持按乡镇/区县/地级市名、省份或行政编码查询。"""
    if not yearbook_available():
        return {"error": "年鉴库未生成（python manage.py yearbook-ingest）"}
    if not name and not district_adcode and not province and not city:
        return {"error": "name、district_adcode、province、city 至少提供一个"}
    conn = _ro_conn()
    try:
        sql = "SELECT * FROM township_yearbook WHERE 1=1"
        args: List[Any] = []
        if name:
            like = f"%{_literal_like(name)}%"
            sql += (
                " AND (full_name LIKE ? ESCAPE '\\' OR township LIKE ? ESCAPE '\\'"
                " OR district LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\')"
            )
            args += [like, like, like, like]
        if district_adcode:
            sql = _append_adcode_clause(sql, args, "district_adcode", district_adcode)
        if province:
            sql += " AND province LIKE ? ESCAPE '\\'"
            args.append(f"%{_literal_like(province)}%")
        if city:
            sql += " AND city LIKE ? ESCAPE '\\'"
            args.append(f"%{_literal_like(city)}%")
        if pub_year:
            sql += " AND pub_year = ?"
            args.append(int(pub_year))
        sql += " ORDER BY pub_year DESC, full_name LIMIT ?"
        limit = max(1, min(int(limit), 2000))
        args.append(limit)
        rows = _rows(conn, sql, tuple(args))
        for r in rows:
            full = json.loads(r["indicators"])
            r["indicators"] = _indicator_filter(full, indicators)
        return {
            "dataset": "township",
            "count": len(rows),
            "rows": rows,
            **({
                "truncated": True,
                "note": "结果截断，可加 pub_year/province/city/adcode 收窄。",
            } if len(rows) >= limit else {}),
        }
    finally:
        conn.close()


def query_county_panel(
    name: str = "",
    *,
    adcode: str = "",
    province: str = "",
    city: str = "",
    year_from: Optional[int] = None,
    year_to: Optional[int] = None,
    indicators: Optional[List[str]] = None,
    limit: int = 100,
) -> Dict[str, object]:
    """县域面板查询（2000-2024）：支持按区县名、省份、地级市或 adcode（含省/市前缀）查询。"""
    if not yearbook_available():
        return {"error": "年鉴库未生成（python manage.py yearbook-ingest）"}
    if not name and not adcode and not province and not city:
        return {"error": "name、adcode、province、city 至少提供一个"}
    conn = _ro_conn()
    try:
        sql = "SELECT * FROM county_panel WHERE 1=1"
        args: List[Any] = []
        if adcode:
            sql = _append_adcode_clause(sql, args, "adcode", adcode)
        if name:
            like = f"%{_literal_like(name)}%"
            sql += (
                " AND (county LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\'"
                " OR province LIKE ? ESCAPE '\\')"
            )
            args += [like, like, like]
        if province:
            sql += " AND province LIKE ? ESCAPE '\\'"
            args.append(f"%{_literal_like(province)}%")
        if city:
            sql += " AND city LIKE ? ESCAPE '\\'"
            args.append(f"%{_literal_like(city)}%")
        if year_from:
            sql += " AND year >= ?"
            args.append(int(year_from))
        if year_to:
            sql += " AND year <= ?"
            args.append(int(year_to))
        sql += " ORDER BY county, year LIMIT ?"
        limit = max(1, min(int(limit), 2000))
        args.append(limit)
        rows = _rows(conn, sql, tuple(args))
        for r in rows:
            full = json.loads(r["indicators"])
            r["indicators"] = _indicator_filter(full, indicators)
        return {
            "dataset": "county_panel",
            "count": len(rows),
            "rows": rows,
            **({
                "truncated": True,
                "note": "结果截断（limit 按行计），可指定 indicators 或年份区间。",
            } if len(rows) >= limit else {}),
        }
    finally:
        conn.close()


# 最浅档不用近白：叠在浅色底图上县界几乎看不见。
_CHOROPLETH_BLUES = ("#9ecae1", "#6baed6", "#4292c6", "#2171b5", "#084594")


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if number == number else None
    if isinstance(value, str):
        text = value.replace(",", "").replace("，", "").strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if number == number else None
    return None


def _pick_indicator_value(indicators: Dict[str, Any], needle: str) -> Optional[float]:
    if needle in indicators:
        return _as_float(indicators[needle])
    folded = needle.strip().lower()
    if not folded:
        return None
    for key, raw in indicators.items():
        if folded in str(key).lower():
            return _as_float(raw)
    return None


def _quantile_breaks(values: List[float], classes: int = 5) -> List[float]:
    ordered = sorted(v for v in values if isinstance(v, float))
    if len(ordered) < 2:
        return []
    classes = max(2, min(classes, len(ordered)))
    breaks = [ordered[0]]
    for index in range(1, classes):
        pos = round(index * (len(ordered) - 1) / classes)
        breaks.append(ordered[pos])
    breaks.append(ordered[-1])
    unique = [breaks[0]]
    for item in breaks[1:]:
        if item > unique[-1]:
            unique.append(item)
    if len(unique) < 2:
        unique = [ordered[0], ordered[-1] if ordered[-1] > ordered[0] else ordered[0] + 1.0]
    return unique


def build_yearbook_choropleth(
    rows: List[Dict[str, Any]],
    boundaries: Dict[str, Any],
    indicator: str,
    *,
    year: Optional[int] = None,
    carry_indicators: Sequence[str] = (),
) -> Dict[str, Any]:
    """Join county-panel rows onto admin polygons and emit a fill choropleth.

    Boundary tools render as outlines. A graded yearbook map needs the value
    on the polygon plus a legend, or the canvas stays a single blue stroke.

    ``carry_indicators``：同一张县域面板里的其它指标，按同一套 adcode /
    名称匹配一并接到面上（只挂属性、不参与分级）—— 供需 / 双变量对比图
    需要一个面层同时带需求与供给两个字段（视觉闭环 QA Case 10）。
    """
    by_code: Dict[str, float] = {}
    by_name: Dict[str, float] = {}
    extra_code: Dict[str, Dict[str, float]] = {}
    extra_name: Dict[str, Dict[str, float]] = {}
    carry = tuple(dict.fromkeys(i for i in carry_indicators if i and i != indicator))
    for row in rows:
        indicators = row.get("indicators") if isinstance(row.get("indicators"), dict) else {}
        code = str(row.get("adcode") or "").strip()
        if code.isdigit():
            code = code.zfill(6)
        name = str(row.get("county") or row.get("name") or "").strip()
        if carry:
            for extra_ind in carry:
                extra_value = _pick_indicator_value(indicators, extra_ind)
                if extra_value is None:
                    continue
                if code:
                    extra_code.setdefault(code, {})[extra_ind] = extra_value
                if name:
                    extra_name.setdefault(name, {})[extra_ind] = extra_value
        value = _pick_indicator_value(indicators, indicator)
        if value is None:
            continue
        if code.isdigit():
            by_code[code.zfill(6)] = value
        if name:
            by_name[name] = value
    features_in = boundaries.get("features") if isinstance(boundaries, dict) else None
    if not isinstance(features_in, list):
        return {"error": "行政区边界不是 FeatureCollection"}
    features: List[Dict[str, Any]] = []
    matched = 0
    for feature in features_in:
        if not isinstance(feature, dict):
            continue
        props = dict(feature.get("properties") or {})
        code = ""
        for key in ("dt_adcode", "adcode", "ct_adcode"):
            raw = props.get(key)
            if raw is not None and str(raw).strip():
                code = str(raw).strip()
                break
        if code.isdigit():
            code = code.zfill(6)
        name = str(props.get("dt_name") or props.get("name") or "").strip()
        value = by_code.get(code)
        if value is None and name:
            value = by_name.get(name)
        field_name = indicator.strip() or "value"
        props[field_name] = value
        extra = extra_code.get(code)
        if not extra and name:
            extra = extra_name.get(name)
        for extra_ind, extra_value in (extra or {}).items():
            props.setdefault(extra_ind, extra_value)
        props["indicator"] = indicator
        if year is not None:
            props["year"] = year
        if value is not None:
            matched += 1
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict):
            continue
        features.append({"type": "Feature", "properties": props, "geometry": geometry})
    field_name = indicator.strip() or "value"
    values = [
        float(f["properties"][field_name])
        for f in features
        if isinstance(f["properties"].get(field_name), float)
    ]
    breaks = _quantile_breaks(values, 5)
    n_classes = max(1, len(breaks) - 1)
    colors = list(_CHOROPLETH_BLUES[-n_classes:])
    legend = {
        "type": "graduated",
        "field": field_name,
        "title": indicator,
        "breaks": breaks,
        "palette": "Blues",
        "palette_colors": colors,
        "method": "quantile",
        "nodata": {"color": "#e5e7eb", "label": "无数据"},
    } if len(breaks) >= 2 else None
    return {
        "algorithm": "map_local_yearbook_choropleth",
        "analysis_type": "choropleth",
        "legend_spec": legend,
        "data": {"type": "FeatureCollection", "features": features},
        "metadata": {
            "indicator": indicator,
            "year": year,
            "matched": matched,
            "features": len(features),
            **({"carried_indicators": list(carry)} if carry else {}),
        },
        "count": matched,
    }


_CENTER_COLS = ("name", "adcode", "lng", "lat", "province", "city", "county")


def lookup_township_center(name: str, adcode: str = "") -> Optional[Dict[str, object]]:
    """乡镇中心点（WGS84，gd-poi-ingest 从高德乡镇级地名回填）；adcode 可选消歧。"""
    if not yearbook_available() or not name:
        return None
    conn = _ro_conn()
    try:
        if adcode:
            r = conn.execute(
                "SELECT name, adcode, lng, lat, province, city, county FROM township_centers "
                "WHERE name = ? AND adcode = ? LIMIT 1",
                (name, str(adcode).zfill(6)),
            ).fetchone()
        else:
            r = conn.execute(
                "SELECT name, adcode, lng, lat, province, city, county FROM township_centers "
                "WHERE name = ? LIMIT 1",
                (name,),
            ).fetchone()
        return dict(zip(_CENTER_COLS, r)) if r else None
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


_REGION_COLS = ("adcode", "province", "city", "county")


def search_regions(
    q: str = "",
    *,
    dataset: str = "county_panel",
    limit: int = 50,
) -> Dict[str, object]:
    """地区目录搜索（REST ``GET /yearbook/regions`` 的服务面）。

    county_panel：省/市/县名或 adcode 前缀 LIKE 匹配，DISTINCT 去重后按
    adcode 排序（确定性）；q 为空 = 全量目录（仍 LIMIT 有界）。township：
    乡镇卷的县级行（district_adcode 连接面）。返回形状与其余查询面同构：
    ``{"available", "dataset", "count", "regions", "truncated"?}``，库未
    生成 = ``{"available": False, "error": ...}``（诚实降级，不假空目录）。
    """
    limit = max(1, min(int(limit or 50), 500))
    if not yearbook_available():
        return {
            "available": False,
            "error": "年鉴库未生成（python manage.py yearbook-ingest）",
        }
    if dataset not in ("county_panel", "township"):
        return {"available": True, "error": f"dataset 词表外: {dataset!r}（county_panel|township）"}
    conn = _ro_conn()
    try:
        needle = f"%{_literal_like(str(q or "").strip())}%"
        if dataset == "county_panel":
            rows = conn.execute(
                "SELECT DISTINCT adcode, province, city, county FROM county_panel "
                "WHERE (? = '' OR county LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' "
                "OR province LIKE ? ESCAPE '\\' OR adcode LIKE ? ESCAPE '\\') "
                "ORDER BY adcode LIMIT ?",
                (
                    str(q or "").strip(),
                    needle,
                    needle,
                    needle,
                    needle,
                    limit + 1,
                ),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT district_adcode, province, city, district FROM township_yearbook "
                "WHERE (? = '' OR district LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' "
                "OR province LIKE ? ESCAPE '\\' OR district_adcode LIKE ? ESCAPE '\\') "
                "ORDER BY district_adcode LIMIT ?",
                (
                    str(q or "").strip(),
                    needle,
                    needle,
                    needle,
                    needle,
                    limit + 1,
                ),
            ).fetchall()
        truncated = len(rows) > limit
        regions = []
        for adcode, province, city, name in rows[:limit]:
            regions.append({
                "adcode": str(adcode or ""),
                "province": province or "",
                "city": city or "",
                "name": name or "",
            })
        out: Dict[str, object] = {
            "available": True,
            "dataset": dataset,
            "count": len(regions),
            "regions": regions,
        }
        if truncated:
            out["truncated"] = True
        return out
    except sqlite3.OperationalError as ex:
        return {"available": True, "error": f"年鉴库查询失败: {ex}"}
    finally:
        conn.close()
