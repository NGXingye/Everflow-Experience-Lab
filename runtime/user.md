# 运行时框架蓝图

> 版本：v0.2.1 · 等级：L3
> 更新：2026-11-28
> 状态：active

---

## 模块结构

`cli.py` 是唯一入口。每次先 `load`：`registry.json` → `control/schema.json` → 分域 `assets.json` → `current.json` → `control/pipeline.json`。规则只来自 schema，限额不许在代码里另开。

| 模块 | 职责 |
| --- | --- |
| `contract_schema.py` | JSON 语法与契约形状 |
| `catalogs.py` | 分域实例解析、登记 |
| `hygiene.py` | 结构检查、模板、槽位是否填完 |
| `durable.py` | 锁、原子写、哈希、工作区快照 |
| `pipeline.py` | 阶段图是否合法 |
| `story_run.py` | 按 current 授权并锁写集 |
| `story_pipeline.py` | 计划、写手包、checkpoint、审阅包 |
| `publication.py` | 正式收录、恢复、下一单元读集 |
| `git_run.py` | 按模块提交；origin 只取 schema 地址；只推 `main` 与 `framework` |
| `task_run.py` | 旧任务关，不混入故事主线 |

运行时只编译和门禁：不做其他事情。

## 业务主线

`current.stage` 与 `unit_id` 决定 `--story-action` 是否可跑。阶段图：`unit_design` → `write` → `review` → `accept`。

1. 已批准 core → `design` / `design_check` 依次写 route、volume、unit；上游必须 formal/accepted，占位不算内容。
2. `plan` 冻结章序、批次、卷纲与单元设计引用、连续性读集、源哈希；有前单元则必须纳入其已提交快照。
3. `writer` 编译本批读包（设计+卷纲+连续性+已完成前缀）→ 填候选 → `checkpoint` 锁前缀。批次是窗口（默认 ≤3 章），单元才是整段阅读。
4. 全章齐后 `cold`（正文+冷读提示，无设计）→ `verify`（设计+连续性+核验提示）→ `decision`：accept / prose_return / design_return / direction_stop。阻断才强制返修；正文或设计哈希变了，旧 PASS 作废。
5. 用户明确确认同一哈希后 `publish`：候选升 `book/chapters/`，写连续性快照。事实要有正文锚；未关闭旧事项必须 carried 或 resolved/exited。
6. `next` 只返回已提交且哈希一致的最新快照，供下一单元装箱。失败则 `recover`，不猜测完成。

## 相关逻辑

调度看 `story_run.py` 的 `dispatch`。编译看 `story_pipeline.py` 的 `compile_writer_batch`、`build_unit_review_package`、`build_continuity_manifest`。收录看 `publication.py` 的 `publish_unit`、`read_published_context`。命令与阶段对照：`control/runtime_interface.md`、`control/pipeline.json`。内容政策：`control/production_flow.md`。Git：`git_run.py` 的 `dispatch`。
