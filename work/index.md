# 工作域

> 版本：v0.2.0 · 等级：L1
> 更新：2026-09-12
> 状态：skeleton

---

## 职责与读序

按单元聚合任务、候选与独立评审。实例只入 assets.json，默认不为 units 另建 index。不收正式正文，也不触发提升。

## 直接子域

<!-- GENERATED_FILE_LIST:START -->
- [assets.json](assets.json)：work 域实例登记与有界分片入口
<!-- GENERATED_FILE_LIST:END -->

## 待初始化文件族

<!-- GENERATED_FAMILY_LIST:START -->
- `work/units/{unit_id}/task.md`（task / L2）：受授权工作单元已建立。
- `work/units/{unit_id}/drafts/{chapter_id}.md`（candidate / L3）：受授权任务已存在。
- `work/units/{unit_id}/review.md`（review / L3）：待审候选与独立审阅者已指定。
- `work/units/{unit_id}/plan.json`（machine_process / L2）：父会话有明确授权与精确来源。
- `work/units/{unit_id}/actors.json`（machine_process / L2）：父会话有明确授权与精确来源。
<!-- GENERATED_FAMILY_LIST:END -->
