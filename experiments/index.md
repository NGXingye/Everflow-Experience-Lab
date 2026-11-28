# 试验域

> 版本：v0.2.1 · 等级：L1
> 更新：2026-11-26
> 状态：active

---

## 读序

先选择直接任务域，再由任务域确定其文件集；不从这里展开所有后代文件。这里不替代全局规则，也没有局部例外。

作者明确发起对照时建立独立试验目录。目录名是本次对照的显示标签，可取简短名称，无须递增 E 编号。A、B 按 unit_id 和 chapter_id 配对。task.md 记录假设、固定条件、比较范围及当前 A 章文件指纹；review.md 记作者选择与理由。A 取单元当前工作稿。B 按整章保存为 b/{chapter_id}.md，场景试改也保留其余正文。comparison.json 使用 story.comparison.v1，仅含 schema、unit_id、chapter_paths；后者以计划中的活章节 ID 映射到试验目录内 B 文件的相对路径。实例登记在 experiments/assets.json。旧样稿没有清单时按独立样稿阅读。

读稿时切换版本只改变显示。若 A 已变，先重新确认比较基准。作者选 B 或局部采用后，父会话把获选范围合回 A，在单元工作单登记裁决并更新 current。

带 comparison.json 的目录是当前写作阶段的临时对照，结束时按 control/production_flow.md 结清。index.md 与 assets.json 是常驻入口。已有 retained_reference 和 accepted_sample 按长期资料单独处置；缺文件先核对来源，不能因目录缺失推定作者已放弃。

## 本级文件与任务入口

<!-- GENERATED_FILE_LIST:START -->
- [assets.json](assets.json)：experiments 域实例登记与有界分片入口
- [index.md](reference/index.md)：试验参考导航
<!-- GENERATED_FILE_LIST:END -->
