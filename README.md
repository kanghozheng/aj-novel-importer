# AJ 小说导入器 · 中文长篇文本的拆章与核验

[English](README.en.md) · [中文使用手册](README.zh-CN.md) · [CLI 参数](docs/cli-reference.md) · Python 3.11+ · [MIT](LICENSE)

把中文长篇原稿拆成可追溯的章文件，分开保存设定与旧大纲，再用清单核对内容。纯本地 Python 命令行，无需模型服务。

## 重导一本书，怎样知道有没有丢稿

作者改写第一章、保留中间四章又续写第六章。只看目录里有六个文件，无法确认哪些文字改过，也无法确认替换中断后原稿还在。用[《借潮簿》](examples/synthetic-novel/)可以复核三个结果。

|问题|本地实测|证据|
|---|---|---|
|版本变化|5 章 → 6 章，4 未改、1 修改、1 新增，两版各 5 份资料|[逐章断言](tests/integration/test_synthetic.py)|
|替换时进程退出|重入返回 6，恢复后文件相对路径及 SHA-256 一致|[故障注入与恢复](engineering/reliability-testing.md)|
|作者已有待确认稿|命中保护条件时拒绝强制替换，原树不变|[保护逻辑](src/aj_novel_importer/services/recovery.py)|

Windows 本地回归 **102 通过、0 失败、1 跳过，包覆盖率 91.66%**。因权限跳过符号链接用例。Ruff、Mypy、架构检查、50 万字合成样本冒烟均通过。[增补前](engineering/validation/baseline.txt) · [最终实测](engineering/validation/final.txt) · [Actions 配置](.github/workflows/ci.yml)。以上仅统计本仓库本地结果。[查看各平台实时执行记录](https://github.com/kanghozheng/aj-novel-importer/actions/workflows/ci.yml)。

以下是五章原稿和五份资料的[两仓联测](https://github.com/kanghozheng/aj-novel-skill/blob/main/engineering/validation/pair.txt)中可复核的关键计数。快速开始只传一份资料，因此结果中的资料数为 1。

```text
verified_chapters=5 verified_materials=5 recovery_warnings=0
```

## 处理路径与取舍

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


[架构说明](docs/architecture.md) · [设计取舍](engineering/trade-offs.md) · [问题发现](engineering/problem-discovery.md)。规则切章可复查，非标准标题仍需人工处理。保留旧目录便于恢复，同时需要额外磁盘空间。

## 快速开始

在新虚拟环境中运行。选择不存在的输出目录，确保原稿位于输出目录外。

```sh
python -m pip install -e ".[dev]"
aj-novel-import preview --source examples/synthetic-novel/借潮簿.txt
aj-novel-import import --source examples/synthetic-novel/借潮簿.txt --output ./demo-book --materials examples/synthetic-novel/过时大纲.md --material-type 过时大纲.md=outline --outline-status partial
aj-novel-import check ./demo-book
```

这个最短示例预期 5 章、1 份资料。加 `--profile generic` 可导出 TXT。完整五份资料与故障注入在临时目录执行。

```sh
python -m pytest tests/integration/test_synthetic.py -q
python -m pytest tests/unit tests/integration tests/regression --hypothesis-profile=ci --cov=aj_novel_importer --cov-report=term-missing --cov-fail-under=90
python -m pytest tests/performance/test_smoke_500k.py -q
```

[历史性能评测](engineering/benchmark-results.md)保留了不同规模和编码的[原始数据](engineering/benchmarks/2026-12-20-v2.json)及[生成方法](engineering/benchmark-methodology.md)。本轮只复跑 500K 冒烟，未重新测量全套吞吐。

## 中断恢复与协作

重导优先输出到新目录。`--force` 整目录替换，未识别的创作文件可能只留在备份。遇到待处理事务先停写，保留日志、暂存和备份。按[恢复步骤](engineering/reliability-testing.md)执行 `aj-novel-import recover ./demo-book` 再 check。无匹配日志时不要尝试强行恢复。

本工具独立运行。[AJ 小说 Skill](https://github.com/kanghozheng/aj-novel-skill) 可读取导出清单，将正文与未确认资料分区，再由助手和作者在另一创作区建档、审稿、回写。配套版本的 `python -m benchmarks.pair --python "<importer-python>"` 从 Skill 仓库运行。

## 边界与后续工作

章节差异目前通过 Python API 获取，仍加载完整快照。自动增量语义分析、自动合稿、人物状态推断未实现。后续可评估只读差异报告和拆并章人工复核。[已知限制](engineering/known-limitations.md)

作者提出稿件保护与复现需求，AI 辅助实现及验证。导入器独立采用 [MIT](LICENSE)，本仓库不包含 Skill 的受限工作流模板。配套 Skill 的上游归属与非商业许可另见其仓库。
