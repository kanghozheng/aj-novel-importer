# 导入可靠性与版本比对

[模拟样本](../examples/synthetic-novel/) · [本轮测试](../tests/integration/test_synthetic.py) · [历史现场摘录](validation/legacy.json) · [当前命令与输出](validation/final.txt)

## 02　目标消失后还可以重导吗

作者给五章原稿附了五份资料。旧版强制替换在移走旧目录后被终止，新目录还没接管。原路径不存在，check 返回 2，暂存、备份和 JSON 日志都在。另一个用例强制重导返回 0，却丢掉了待确认手稿。成功生成新清单并不能证明旧创作被保留。

[目录切换](../src/aj_novel_importer/services/recovery.py) 在同级建暂存和备份，先写 BACKUP_PENDING，移走旧目录，再写 COMMIT_PENDING 并切换。日志先落临时文件、flush、fsync 后重命名，Windows 文件锁有界重试。普通异常可补偿，强杀不会执行异常清理。现在保留强制替换的旧树，识别到项目状态文件或待确认、审读中的非占位文件就拒绝替换。其他自定义文件仍可能只在备份。优先选择新目录，代价是占用额外磁盘。

`test_real_process_crash` 在 pytest 临时目录调用真实 CLI，在写完第二阶段日志后让子进程 `os._exit(77)`。77 是测试信号。断言目标缺失、三类残留存在、备份文件相对路径与 SHA-256 全相等、重入返回 6。停止所有写入后使用 [recover](../src/aj_novel_importer/cli.py) 再 check。

```sh
python -m aj_novel_importer recover ./book
python -m aj_novel_importer check ./book
```

只对存在待处理日志的目录执行。唯一匹配且路径合规时，目标若存在只核验，否则核验备份后恢复。测试要求恢复后全树文件哈希相等，日志改为 .resolved，暂存仍保留。命令自身验证清单内文件，测试额外对比整树。日志歧义、备份不可验证时保留现场，禁止盲目覆盖。另见[日志写失败与回滚](../tests/integration/test_local_recovery.py)。单写者、同卷、本地文件系统限定，没有数据库级 ACID、跨机锁或断电持久性保证。

## 04　修订后哪些章要重读

同一本书先导出 A，再把第一章“两粒河沙”改成“三粒河沙”，保留第二至五章，追加预写的第六章，导出 B。文件名和序号无法单独表达改写与插章。[Python 服务](../src/aj_novel_importer/services/incremental.py) 用章节快照、指纹与相似度匹配。[test_revision](../tests/integration/test_synthetic.py) 对比两份经过 check 的清单，逐章断言 modified、四个 unchanged、added，无歧义，两版资料各五份且 A 的哈希未变。差异标注供复核，仍读取完整快照，未自动推断受影响剧情或合并创作。大幅重写与拆并章见[限制](known-limitations.md)。

## 复现约定

从仓库根目录用 Python 3.11 新虚拟环境安装 `python -m pip install -e ".[dev]"`，执行 `python -m pytest tests/integration/test_synthetic.py -q`。完整命令和依赖见[增补前](validation/baseline.txt)和[增补后](validation/final.txt)。覆盖率仅针对 aj_novel_importer，包含单元、集成、回归，不累计单跑的架构用例和 500K 冒烟。Windows 缺少链接权限时跳过链接用例。新增三例使通过数 99 → 102，覆盖率 91.63% → 91.66%，未更改门槛。结果来自带未提交修订的本地树，日志列出 HEAD 与内容摘要。各平台运行状态以 [Actions](https://github.com/kanghozheng/aj-novel-importer/actions/workflows/ci.yml) 为准。
