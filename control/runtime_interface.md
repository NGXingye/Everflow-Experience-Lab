# 运行入口

> 版本：v0.2.2 · 等级：L1
> 更新：2026-11-28
> 状态：active

---

## 主线命令

入口为 `python runtime/cli.py --story-action 操作 --request-json JSON对象`。机器不自动推进 current。

写作阶段等待读稿时，`--signal` 与 `--check-stage` 是只读查询。author_read_pending 表示等待作者决定；author_revision_pending 表示已有一项确认的改动要求。两者都返回 entry、next_action 和空写集。父会话从 entry 取回保留项与授权方式；接手和清空摘要的时机见 control/production_flow.md。

- unit_design：design 接 read_set/write_path，类型为 route/volume/unit；design_check 接 pack_id；plan 接完整计划。
- 设计获准后，init_chapters 接 unit_design_ref 与有序 titles，生成候选章 ID、带标题的空槽和登记，返回可供 plan 使用的章序与路径。重复请求复核已有空槽。随后用 --sync-indexes 更新索引。
- write：writer 接 batch_index；checkpoint 接 batch_index/completed_ids/pack_id。不逐章交用户。
- trial_writer 接 batch_index。在 write 阶段只读编译同批试写包，带相同卷纲、单元设计、章序和本批之前的接续。只交付章名与 ID，写手在答复中交试稿。writer、trial_writer 与 verify 共用 schema.story.style_standard，cold 保持独立。
- review：cold 接空对象，含冷读提示；verify 接 body_hash/cold_observations 与核验提示；decision 接独立决定。证据含 chapter_id/location/impact/action/severity；返修另含 return_scope/preserve。
- accept：publish 接 confirm_body_hash/delta；delta 含 facts/open_threads/closed_threads/status/consumer。facts 须有正文锚与人物认知。前单元未关闭事项必须 carried 或 resolved/exited。
- next 只返回已提交且仍一致的最新快照。

Git 入口为 `--git-action`。`init` 在主干 `main` 建库；`commit` 按 schema 模块只提交对应路径；`snapshot` 复制只读 `framework`。`remote` 把 origin 绑到 schema.git.remote_url；`push` 只接收 branch 为 main 或 framework，工作区不干净则拒绝。作者身份只在当次提交请求里给出。不改用户身份配置，不 force，不 amend。过程目录、密钥和 references/prose 不入库。

## 查询与限额

容量只取 schema。超限拆、退回或停止。工程骨架至此冻结；仅当真实内容生产出现具体阻断时再改运行时。
