# app/lib/cartography/fonts — vendored CJK 字体（ADR-0157 P3/P6）

- 文件：`NotoSansSC-Regular-subset.ttf`（2,313,872 bytes，wght=400 静态实例 + 子集）
- SHA-256：`e663ffa46b7db86f2be8eb6a88f111c19307d6f4a72e71b64bf137fa4eb1fcc7`
  （`frontend/public/fonts/` 副本逐字节一致）。
- 许可：SIL Open Font License 1.1（`OFL.txt`，SHA-256
  `1c05c68c34f9708415aada51f17e1b0092d2cea709bf4a94cd38114f9e73d7d9`）——
  可随仓再分发，web/embedding 均允许。
- 来源：google/fonts `ofl/notosanssc/NotoSansSC[wght].ttf`（2026-09 主干）。

## 身份与覆盖

- OS/2 weight class = 400，UPEM = 1000，`maxp.numGlyphs = 7777`，best cmap = 7547 码位。
- ASCII U+0020–U+007E 95/95；可打印 GB2312 7445/7445；CJK 统一表意文字覆盖
  GB2312 的 6763 个汉字。CJK Extension A/B、兼容表意文字与 emoji 不在子集中。
- 二进制 name table 仍保留 `Noto Sans SC Thin` / `NotoSansSC-Thin`，与静态
  wght=400 的文档身份不一致。这是已知元数据异常；运行族名
  `Noto Sans SC Embedded` / `NotoSansSC` 是受控别名，不声称二进制内部名已修复。
- 缺字必须走受控 fallback 或 typed diagnostic；注册成功不等于每个 glyph 都有覆盖。

## 子集构建（可复现）

```bash
# 1) 实例化可变字体为静态 wght=400
python -m fontTools.varLib.instancer 'NotoSansSC[wght].ttf' wght=400 -o noto-static.ttf
# 2) 子集字符集 = ASCII 0x20-0x7E + CJK 常用标点 + GB2312 全表（6763 汉字，共 7545 字符）
python -m fontTools.subset noto-static.ttf --text-file=charset.txt -o NotoSansSC-Regular-subset.ttf
```

字符集生成器与构建命令由 ac-08 线维护（任务书 §8 记录）；子集含 7777 字形、
cmap 7547 码位。导出路径必须用真实 `cmap`/`hmtx` 或渲染器度量，不能把
“字体已加载”当作“所有文字均可读”。

`metrics-v1.json` 是同一字体的确定性 advance manifest（90,652 bytes），由
`python scripts/generate_cartographic_font_metrics.py` 生成、
`--check` 校验；Python font authority 与 TS `label-font-profile.ts` 共享它，
避免浏览器与后端采用不同估宽。

## 消费方与跨格式合同

1. **前端 PDF**：`frontend/public/fonts/` 同字节副本。`pdf-font.ts` 只有在实际
   jsPDF 文档完成 VFS/addFont/setFont 且活动字体带 Unicode 度量后才报告
  `fontEmbedded=true`；损坏 TTF 被 jsPDF 吞掉时恢复标准字体并走栅格化披露。
  `pdf-font.ts` 还解析实际 cmap；请求字符缺字时 `glyphCoverage='missing'`，
  不进入矢量文本路径，并在 `pdf_text_rasterized_cjk` detail 中列出缺字。

2. **后端纸面/PDF**：本目录由 `print_layout_authoring/fonts.py` 用 fontTools
   `cmap`/`hmtx` 实测宽度、缺字与 fallback；PDF 路径按现有 renderer 嵌入子集。
3. **SVG**：保留真实 `<text>`，使用受控 family stack；standalone SVG 不嵌入字体
   字节，查看器/离线环境需安装兼容字体。产物不得声称字体已嵌入。
4. **PNG**：现有 G34 路径经 `rsvg-convert` + host fontconfig 栅格化；像素尺寸与
   DPI 可验证，但文字不可检索，实际解析字体依赖宿主。
5. **live MapLibre**：默认 glyph URL 仍是 `demotiles.maplibre.org`（可由
   `NEXT_PUBLIC_MAP_GLYPHS_URL` 覆盖）；它不是本目录的离线 glyph server。
   固定纸面导出与 live 交互只承诺同一字体/度量合同下的语义与几何容差，不承诺
   任意设备逐像素一致。

> 同一份构建产物双面部署：前端容器与后端容器文件系统独立，各自需要一份。
> 修订字体时在两侧同步替换并更新本说明；不得删除旧资产导致历史作品不可渲染。
