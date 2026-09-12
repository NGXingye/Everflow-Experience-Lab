# 运行入口

> 版本：v0.2.0 · 等级：L1
> 更新：2026-09-12
> 状态：active

---

## 日常对话

用户只需说讨论、设计本单元、继续写、审读、接受这版或暂停。父会话映射为 current 中唯一入口。长线、卷纲和核心资产按用户授权建立、审定。下一步内容工作是旧资产盘点与新版本核心设定裁定，不自动启动写作。

## 准备

父会话从 schema 模板创建空槽并登记。路径为已批准核心 → design 写长线 → 用户批准 → design 写卷纲 → 用户批准 → design 写单元。actors 顶层只有 identities 与 instances。plan 字段只查 schema.story；有正式章时必须纳入书尾已提交快照。计划不可原地覆盖。

## 主线命令

入口为 `python runtime/cli.py --story-action 操作 --request-json JSON对象`。机器不自动推进 current。

- unit_design：design 接 read_set/write_path，类型为 route/volume/unit；design_check 接 pack_id；plan 接完整计划。
- write：writer 接 batch_index；checkpoint 接 batch_index/completed_ids/pack_id。不逐章交用户。
- review：cold 接空对象，含冷读提示；verify 接 body_hash/cold_observations 与核验提示；decision 接独立决定。证据含 chapter_id/location/impact/action/severity；返修另含 return_scope/preserve。
- accept：publish 接 confirm_body_hash/delta；delta 含 facts/open_threads/closed_threads/status/consumer。facts 须有正文锚与人物认知。前单元未关闭事项必须 carried 或 resolved/exited。
- next 只返回已提交且仍一致的最新快照。

Git 入口为 `--git-action`。`init` 在主干 `main` 建库；`commit` 按 schema 模块只提交对应路径；`snapshot` 从当前提交复制只读分支（默认 `framework`）作骨架副本，不切换工作区。作者身份只在本次请求里给出，不写 git config。禁止 push、force、amend 与配置改写。过程目录与密钥文件不入库。

## 查询与限额

容量只取 schema。超限拆、退回或停止。工程骨架至此冻结；仅当真实内容生产出现具体阻断时再改运行时。
