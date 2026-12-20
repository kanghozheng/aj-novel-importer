# AJ 小说导入器

[English](README.en.md) · Python 3.11+ · [MIT](LICENSE)

把中文长篇原稿按卷、章拆成独立文件，同时保留原文位置、作者资料和校验清单。导入过程在本机完成，无需大模型或数据库。

## 用《北辰行纪》试一次

[示例原文](examples/sample-novel/sample_novel.txt)的第二卷从“第一章”重新编号。第 8 行还有一句“第一章讲的是十年前那场大雪”。导入器将它留在对话中，同时把判断依据写进[审阅报告](examples/sample-manifest/import_report.md)。

在仓库根目录激活虚拟环境，选择一个还不存在的输出目录，依次执行以下命令。

```shell
python -m pip install -e ".[dev]"
aj-novel-import preview --source examples/sample-novel/sample_novel.txt
aj-novel-import import --source examples/sample-novel/sample_novel.txt --output ./my_project --materials examples/sample-outline/outline.md --materials examples/sample-outline/worldbuilding.yaml --material-type outline.md=outline --material-type worldbuilding.yaml=worldbuilding --outline-status complete
aj-novel-import check ./my_project
```

校验结果应包含 `verified_chapters=5 verified_materials=2 recovery_warnings=0`。5 份正文文件包括 1 份卷前导读和 4 份章节文件，另外两份资料是大纲和世界观设定。

```text
my_project/
├── 正文/
│   ├── 0000_front_matter.md
│   ├── vol_001_第一卷_朔风初起/
│   └── vol_002_第二卷_沧浪问道/
├── project_materials/
├── 待确认/
├── 审读/
├── import_manifest.json
├── import_report.md
└── workspace_meta.json
```

- `正文/` 保存分章文本，`project_materials/` 保存作者资料。请将修改建议和派生内容放在 `待确认/` 或 `审读/`。
- `import_manifest.json` 记录章节来源与哈希，`import_report.md` 供人工复核。添加 `--profile generic` 可导出纯文本章节。
- **注意**　`--force` 会替换整个目标目录。原稿和模板应存放在目录之外。路径冲突时程序返回退出码 6。

## 从原稿到导出目录

```mermaid
flowchart LR
    A[原稿] --> B[检测编码]
    B --> C[扫描章节边界]
    C --> D[按字节区间导出]
    E[大纲与设定] --> F[分区暂存]
    D --> F
    F --> G{回读校验}
    G -->|通过| H[发布目录]
    G -->|失败| I[清理暂存]
```

| 工程问题 | 处理方式 | 验证依据 |
|---|---|---|
| 切章是否遗漏原文 | 记录字节区间，检查未归属字节与非空白字符流 | [数据契约](docs/data-contracts.md) |
| 导出时目标被占用 | 先暂存并回读校验，替换失败时尝试恢复原目录 | [故障注入测试](tests/integration/test_recovery.py) |
| 原文和输出路径重叠 | 写入前检查路径及文件别名，强制替换也不能绕过检查 | [原稿保护测试](tests/integration/test_input_protection.py) |
| 中间插章后编号改变 | Python 服务用内容指纹、标题和字符三元组比对，保留歧义项 | [200 章增量测试](tests/integration/test_incremental.py) |

## 合成语料实测（历史协议 2，非本次重跑）

![五组合成语料的平均耗时与进程峰值内存](docs/benchmark.svg)

| 语料 | 章节 | 轮数 | 平均耗时（秒） | P95（秒） | 峰值 RSS（MiB） | 误切 / 漏切 |
|---|---:|---:|---:|---:|---:|---:|
| 500K (UTF-8) | 167 | 5 | 4.673 | 4.786 | 39.45 | 0 / 0 |
| 1M (UTF-8) | 334 | 5 | 8.955 | 9.037 | 43.38 | 0 / 0 |
| 2M (UTF-8) | 667 | 5 | 18.775 | 20.137 | 53.52 | 0 / 0 |
| 2M (GB18030) | 667 | 5 | 20.240 | 20.582 | 53.89 | 0 / 0 |
| Stress-10K | 10,000 | 3 | 120.782 | 124.621 | 252.54 | 0 / 0 |

测试环境为 Windows、Python 3.11.7，开启了内存追踪。5 轮预热不计入统计，23 轮正式导入全部通过内容守恒检查。两项回滚测试独立执行。结果仅覆盖这些合成样本，不能推断任意真实书稿的准确率。每组只有 3 至 5 轮，P95 仅供参考。

[逐轮原始数据](engineering/benchmarks/2026-12-20-v2.json) · [复现方法](engineering/benchmark-methodology.md) · [完整结果](engineering/benchmark-results.md)

## 开发与复核

```shell
python -m pytest tests/unit tests/integration tests/regression
python -m pytest tests/performance/test_smoke_500k.py
python -m tests.performance.verify_benchmark engineering/benchmarks/2026-12-20-v2.json
```

[命令行参数](docs/cli-reference.md) · [架构说明](docs/architecture.md) · [工程记录](engineering/engineering-log.md) · [已知限制](engineering/known-limitations.md) · [版本记录](CHANGELOG.md)

## 本地修订版的重导与恢复

建议每次导入新目录，运行 `check` 后再按章比对。保留原始导入目录，另建创作区。导入器不推断人物、时间线、伏笔和剧情，也不合并作者的改稿。AJ 技能升级后先运行 `python scripts/湖仓.py sync --dir 书目录`。Markdown 与 generic TXT 均按清单识别正文，大纲和未确认资料须显式检索。

`--force` 整目录替换，成功后保留同级 `.aj_backup_*`。检测到根目录项目状态或待确认、审读中的非占位文件会拒绝替换并返回 6。其他自定义文件可能只保留在备份内。

若切换中断，先停止其他写入，保留日志、暂存目录和备份。用本地源码环境运行 `python -m aj_novel_importer recover 目标目录`，再运行 `python -m aj_novel_importer check 目标目录`。目标存在时只校验，缺失时校验并恢复备份。仅处理可唯一匹配的事务。若失败请保留现场人工核对，禁止强制重试。
