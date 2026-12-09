"""政府开放数据适配器"""
import asyncio
import logging
import aiohttp
import csv
import io
from datetime import datetime, timezone
from typing import Optional
from app.adapters.base import BaseDataAdapter, DataSource
from app.services.explorer.models import (
    RawContent, StructuredData, FieldInfo, SearchContext, DataSourceQualityScore,
)
from app.services.explorer.quality_engine import QualityEngine
from app.core.network import create_client_session, get_base_headers
# create_client_session (#2387) mounts SafeResolver connect-time DNS pin —
# pre-flight validate_url alone cannot stop rebinding to IMDS after resolve.

logger = logging.getLogger(__name__)


class GovDataAdapter(BaseDataAdapter):
    """政府开放数据适配器"""

    name = "gov_data"
    supported_query_types = ["poi_list", "boundary", "statistics"]

    # 已知的政务数据平台 — 硬编码已于 DS9（ADR-0179）清零：平台清单唯一
    # 来源是 config/sources/*.yaml（protocol: gov_portal），经
    # ``SourceRegistryService.gov_platforms()`` 读取；注册表装载失败时
    # fail-loud（空清单 + WARNING），绝不回退到伪造/过期的内置清单。
    PLATFORMS = {}

    def __init__(self):
        self.quality_engine = QualityEngine()

    @classmethod
    def _platforms(cls) -> dict:
        """政务平台清单：源注册表为准（config/sources）。装载失败 → 空清单
        + WARNING（fail-loud：宁缺毋假）。"""
        try:
            from app.services.data_fabric.source_registry import source_registry_service

            return source_registry_service.gov_platforms()
        except Exception as e:  # noqa: BLE001 — discovery resilience over loud crash here
            logger.warning("[GovDataAdapter] source registry unavailable (%s); "
                           "no gov platforms available this round", e)
            return {}

    async def discover(self, query: str, context: SearchContext) -> list[DataSource]:
        """探测政府开放数据平台"""
        sources = []

        for platform_id, config in self._platforms().items():
            try:
                found = await self._search_platform(platform_id, config, query)
                sources.extend(found)
            except Exception as e:
                logger.warning(f"Gov platform {platform_id} search failed: {e}")

        return sources

    async def _search_platform(
        self, platform_id: str, config: dict, query: str
    ) -> list[DataSource]:
        """搜索单个平台"""
        # 简化实现：构造搜索 URL
        search_url = config["search_url"]
        params = {"keyword": query, "page": 1, "size": 10}

        import urllib.parse
        from app.services.data_fabric.security import DataFabricSecurity

        current_url = search_url
        request_params: Optional[dict] = params
        max_redirects = 3
        data = None

        async with await create_client_session(headers=get_base_headers()) as session:
            for _ in range(max_redirects + 1):
                try:
                    DataFabricSecurity.validate_url(current_url, allow_private=False)
                except Exception as e:
                    logger.warning(
                        f"[GovDataAdapter] SSRF block for search URL {current_url}: {e}"
                    )
                    raise ValueError(
                        f"Unsafe or invalid search URL blocked: {e}"
                    ) from e

                async with session.get(
                    current_url,
                    params=request_params,
                    timeout=aiohttp.ClientTimeout(total=15),
                    allow_redirects=False,
                ) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        location = resp.headers.get("Location")
                        if not location:
                            return []
                        current_url = urllib.parse.urljoin(current_url, location)
                        request_params = None
                        continue
                    if resp.status != 200:
                        return []
                    data = await resp.json(content_type=None)
                    break
            else:
                return []

        # 解析结果（不同平台格式不同，这里做通用解析）
        payload = data.get("data") if isinstance(data, dict) else None
        items = payload.get("items", []) if isinstance(payload, dict) else []
        if not items:
            items = data.get("results", []) if isinstance(data, dict) else []

        sources = []
        for item in items if isinstance(items, list) else []:
            try:
                if not isinstance(item, dict):
                    raise ValueError("result item is not an object")
                try:
                    estimated_rows = max(0, int(item.get("row_count") or 0))
                except (ValueError, TypeError, OverflowError):
                    estimated_rows = 0
                source = DataSource(
                    id=f"gov_{platform_id}_{item.get('id', 'unknown')}",
                    name=item.get("title") or "未知数据集",
                    description=item.get("description") or "",
                    url=item.get("link") or "",
                    format=self._guess_format(item.get("link") or ""),
                    published_at=self._parse_date(item.get("publish_time") or ""),
                    estimated_rows=estimated_rows,
                    metadata={"platform": platform_id, "source_url": item.get("link", "")},
                )
            except (ValueError, TypeError, AttributeError):
                logger.warning("[GovDataAdapter] skipped malformed result from %s", platform_id)
                continue
            sources.append(source)
            if len(sources) == 5:
                break

        return sources

    async def quick_assess(self, query: str, source: DataSource) -> DataSourceQualityScore:
        """快速质量评估"""
        # 时效性
        temporal = 0.5
        if source.published_at:
            temporal = self.quality_engine.calc_temporal_score(
                "education", source.published_at
            )

        # 主题匹配
        thematic = self.quality_engine.calc_thematic_score(
            user_intent=query,
            dataset_title=source.name,
            dataset_description=source.description,
        )

        # 空间覆盖（政府数据通常是全市范围）
        spatial = 0.3  # 默认覆盖全市，需要过滤

        # 字段完整度（尚未下载，估算）
        field = 0.7 if source.format in ("csv", "xlsx") else 0.4

        # 坐标精度（政府数据通常有地址但无坐标）
        precision = 0.3

        return self.quality_engine.assess_overall(temporal, thematic, spatial, field, precision)

    async def fetch(self, source: DataSource) -> RawContent:
        """下载数据集"""
        if not source.url:
            raise ValueError("Source URL is empty")

        MAX_SIZE = 50 * 1024 * 1024  # 50MB
        current_url = source.url
        max_redirects = 3
        chunks = []

        import urllib.parse
        from app.services.data_fabric.security import DataFabricSecurity

        async with await create_client_session(headers=get_base_headers()) as session:
            for _ in range(max_redirects + 1):
                try:
                    DataFabricSecurity.validate_url(current_url, allow_private=False)
                except Exception as e:
                    logger.warning(f"[GovDataAdapter] SSRF block for URL {current_url}: {e}")
                    raise ValueError(f"Unsafe or invalid source URL blocked: {e}") from e

                async with session.get(
                    current_url,
                    timeout=aiohttp.ClientTimeout(total=30),
                    allow_redirects=False,
                ) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        location = resp.headers.get("Location")
                        if not location:
                            raise RuntimeError(f"Redirect HTTP {resp.status} with missing Location header")
                        current_url = urllib.parse.urljoin(current_url, location)
                        continue

                    if resp.status != 200:
                        raise RuntimeError(f"Download failed: HTTP {resp.status}")

                    cl_header = resp.headers.get("Content-Length")
                    if cl_header and cl_header.isdigit() and int(cl_header) > MAX_SIZE:
                        raise RuntimeError(f"File too large: {int(cl_header)} bytes > {MAX_SIZE}")

                    total_bytes = 0
                    async for chunk in resp.content.iter_chunked(65536):
                        total_bytes += len(chunk)
                        if total_bytes > MAX_SIZE:
                            raise RuntimeError(f"File too large: exceeds {MAX_SIZE} bytes during streaming download")
                        chunks.append(chunk)
                    break
            else:
                raise RuntimeError("Too many redirects during download")

            data = b"".join(chunks)

        return RawContent(
            data=data,
            content_type=self._content_type_from_format(source.format),
            encoding=self._detect_encoding(data),
        )

    async def parse(self, raw: RawContent) -> StructuredData:
        """解析 CSV/Excel 为结构化数据。

        The underlying ``_parse_csv`` / ``_parse_excel`` are synchronous
        (``csv.DictReader``, ``openpyxl.load_workbook``) and can block for the
        full parse of a large file (up to the 50MB fetch cap). Offload them to
        the default thread pool so the Celery worker's event loop stays
        responsive - matches the house pattern (rag/engine.py, stac_client.py).
        """
        if raw.content_type == "text/csv":
            return await asyncio.to_thread(self._parse_csv, raw)
        elif raw.content_type == "application/vnd.ms-excel":
            raise ValueError("Legacy .xls is unsupported; convert the file to .xlsx or CSV")
        elif raw.content_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
            return await asyncio.to_thread(self._parse_excel, raw)
        else:
            raise ValueError(f"Unsupported format: {raw.content_type}")

    def _parse_csv(self, raw: RawContent) -> StructuredData:
        """解析 CSV"""
        text = raw.data.decode(raw.encoding, errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)

        fields = []
        if rows:
            for key in rows[0].keys():
                sample = [r.get(key) for r in rows[:5] if r.get(key)]
                null_count = sum(1 for r in rows if not r.get(key))
                fields.append(FieldInfo(
                    name=key,
                    sample_values=sample,
                    nullable_ratio=round(null_count / len(rows), 4),
                ))

        return StructuredData(rows=rows, fields=fields)

    def _parse_excel(self, raw: RawContent) -> StructuredData:
        """解析 Excel（简化：依赖 openpyxl）"""
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError("openpyxl not installed, cannot parse Excel files")

        wb = openpyxl.load_workbook(io.BytesIO(raw.data), read_only=True, data_only=True)
        try:
            ws = wb.active
            if ws is None:
                raise ValueError("Excel workbook has no active sheet")
            values = ws.iter_rows(values_only=True)
            headers = list(next(values, ()))
            # Ragged rows are routine in real spreadsheets (a trailing extra
            # cell, a truncated row). csv.DictReader tolerates them, so this
            # path must too: short rows are padded with None (restval) and
            # surplus cells are kept under the None rest key. strict=True here
            # aborted the entire dataset on the first row whose cell count
            # differed from the header row.
            rows = []
            for row in values:
                cells = list(row)
                if len(cells) < len(headers):
                    cells.extend([None] * (len(headers) - len(cells)))
                entry = dict(zip(headers, cells))
                if len(cells) > len(headers):
                    entry[None] = cells[len(headers):]
                rows.append(entry)
        finally:
            wb.close()

        fields = []
        if rows:
            for key in headers:
                sample = [r.get(key) for r in rows[:5] if r.get(key)]
                null_count = sum(1 for r in rows if not r.get(key))
                fields.append(FieldInfo(
                    name=key,
                    sample_values=sample,
                    nullable_ratio=round(null_count / len(rows), 4),
                ))

        return StructuredData(rows=rows, fields=fields)

    @staticmethod
    def _guess_format(url: str) -> str:
        # Gov portal links routinely append query strings (?download=1) or
        # serve mixed-case extensions. Match the URL path only and fold case,
        # otherwise these links were reported as "unknown" → content_type
        # application/octet-stream → parse() rejected every fetched file.
        import urllib.parse

        path = urllib.parse.urlsplit(url).path.lower()
        if path.endswith(".csv"):
            return "csv"
        elif path.endswith(".xlsx"):
            return "xlsx"
        elif path.endswith(".xls"):
            return "xls"
        elif path.endswith(".json"):
            return "json"
        return "unknown"

    @staticmethod
    def _content_type_from_format(fmt: str) -> str:
        mapping = {
            "csv": "text/csv",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "xls": "application/vnd.ms-excel",
            "json": "application/json",
        }
        return mapping.get(fmt, "application/octet-stream")

    @staticmethod
    def _detect_encoding(data: bytes) -> str:
        """检测编码：优先 UTF-8，回退 GBK"""
        try:
            data.decode("utf-8")
            return "utf-8"
        except UnicodeDecodeError:
            return "gbk"

    @staticmethod
    def _parse_date(date_str: str) -> Optional[datetime]:
        """解析日期字符串

        Gov platform publish_time strings carry no UTC offset, so the parsed
        value is normalized to timezone-aware UTC (issue #482): a naive
        datetime later reaches ``datetime.now(timezone.utc) - published_at``
        in QualityEngine.calc_temporal_score and raises TypeError, killing
        the discover task (and the whole chain) after its retries. House
        convention for offset-less inputs (services/temporal/*, services/
        jobs/*): assume UTC.
        """
        if not date_str:
            return None
        for fmt in ("%Y-%m-%d", "%Y-%m", "%Y/%m/%d", "%Y%m%d"):
            try:
                return datetime.strptime(date_str, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None
