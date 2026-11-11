# tests/manual

一次性人工核查脚本（非 pytest 用例，不参与 CI）。运行前先启动对应版本的 Web 服务：
源码版默认 8010，打包版默认 8000。截图输出到 `tests/.artifacts/manual/`（可再生，勿提交）。

- `verify_defects.py` — 真实点击复核可疑缺陷（可用 `OV_BASE` 覆盖地址）
- `verify_layout.py` — 表格列对齐 / 下拉中文化 / 结果树批次名核查
- `probe_packaged.py` — 对打包版 exe 做只读探针（先启动 `release/green/OV双层PDF转换器/OV双层PDF转换器.exe`）
