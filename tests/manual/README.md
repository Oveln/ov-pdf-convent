# tests/manual

一次性人工核查脚本（非 pytest 用例，不参与 CI）。运行前先启动源码版 Web 服务（默认 8010，
可用 `OV_BASE` 覆盖）。截图输出到 `tests/.artifacts/manual/`（可再生，勿提交）。

- `verify_defects.py` — 真实点击复核可疑缺陷
- `verify_layout.py` — 表格列对齐 / 下拉中文化 / 结果树批次名核查
