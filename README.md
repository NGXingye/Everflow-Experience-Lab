# Everflow Experience Lab

> 版本：v0.7.0 · 等级：L3
> 更新：2026-09-12
> 状态：skeleton_ready

---

## 本版范围

整单元生产骨架已闭合：核心设定 → 长线/卷纲 → 单元设计 → 批次写作 → 整单元审阅 → 收录与连续性交接。未填写新故事，未启动真实生产。保留实验样稿与来源。工程骨架冻结；只在真实内容生产出现具体阻断时再改运行时。

先看 [运行时框架蓝图](runtime/user.md)。模型从 [生产蓝图](control/production_flow.md) 进入，不把用户说明列入默认读集。下一步内容工作是旧资产盘点与新版本核心设定裁定，不是自动写作。

## 使用路径

父会话先读 current。用户正常对话，不填控制 KV。唯一公开入口是 `python runtime/cli.py`。`--story-action` 执行有界生产；`--git-action` 分类提交。主干 `main` 用于后续生产，`framework` 为骨架副本。验证：`python -B -X utf8 -m unittest discover -s runtime/tests -p "test*.py"`。机检通过不证明故事好看。

## 领域树

- [core](core/index.md)：阅读承诺与不变量
- [canon](canon/index.md)：经批准的设定
- [design](design/index.md)：长线、卷纲与单元设计
- [work](work/index.md)：单元计划、候选与评审
- [book](book/index.md)：正式正文及章序
- [continuity](continuity/index.md)：正式事实与定向接续
- [control](control/index.md)：规则、协议与阶段
- [experiments](experiments/index.md)：保留试验
